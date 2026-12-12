"""
tui/widgets.py

ROADMAP_v2 §16 widgets. Presentation only -- nothing here reaches into
harness state or does I/O; tui/app.py feeds them.

THE RULE SAID "nothing here imports core/" UNTIL BATCH 145, and the one
import it now has is the reason the wording moved rather than the rule.
`core/ansi.py` is a pure text transform -- it imports `__future__` and
nothing else, holds no harness state, touches no widget and does no I/O,
which its own docstring says in those words. It lives in `core/` because
the pty reader needs it too, not because it is harness machinery; it is
the same KIND of module as `tui/markdown.py`, one directory over. A second
copy here is what the rule would actually have bought, and that is the
two-copies-of-one-decision shape (EP6, #157) that `core/ansi.py`'s own
docstring refuses -- and batch 144 had just spent a whole surface undoing
it for the secret redactors. The part of the rule that matters is intact:
nothing here reads config, storage, a session or a tool.
"""

import time
import webbrowser
from contextlib import contextmanager
from dataclasses import dataclass

from rich import box
from rich.cells import cell_len
from rich.console import Console
from rich.measure import measure_renderables
from rich.segment import Segment
from rich.style import Style
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text
from textual.binding import Binding
from textual.content import Content
from textual.dom import NoScreen
from textual.message import Message
from textual.reactive import reactive
from textual.strip import Strip
from textual.widgets import ContentSwitcher, RichLog, Static, TextArea

from core import live_runs, usage_view
from core.ansi import AnsiStripper
from prompts.system_prompts import pass_label
from tui import diffs, markdown, ravens, themes
from tui.commands import registry as commands
from tui.meters import short_count


def as_content(text: Text) -> Content:
    """A Rich ``Text`` as the ``Content`` textual would build from it anyway.

    ``Static.update`` routes its argument through ``visual.visualize()``,
    which special-cases a Rich ``Text`` into
    ``Content.from_rich_text(obj, console=widget.app.console)`` -- and
    ``self.app`` RAISES outside a running app. Every panel in this module is
    built bare in the suite (``ThinkingIndicator._redraw``'s guard is the
    same fact one door along), so handing textual a ``Text`` turned every
    such construction into an error about the event loop.

    ``Content.from_rich_text`` itself takes ``console=None`` and falls back
    to ``RichStyle.parse``, so doing the conversion HERE is what removes the
    app lookup. Parity rather than approximation, measured: over 1085
    (theme, role) style strings across all 35 selectable themes the console
    changes not one span. ``role_styles`` emits literal Rich style strings
    (``bold #0178D4``, ``dim italic``, ``green``) and never a textual CSS
    variable, and those are exactly what ``RichStyle.parse`` reads.

    The other half is what does NOT survive: ``Content`` carries no
    ``no_wrap`` and no ``overflow``, and ``from_rich_text`` drops both.
    Textual's own call drops them too, so a widget that set them on its
    ``Text`` lost them the moment the pin moved -- silently, and with no
    test able to see it. They are ``text-wrap`` / ``text-overflow`` in
    ``app.tcss`` now; see ``#agent-panel`` and ``#thread-crumb``.
    """
    return Content.from_rich_text(text)


# Animation cadence. Slow enough to read, and paused outright while tokens
# are streaming -- a redraw loop competing with token deltas is the one
# place the mascot can cost responsiveness rather than just effort.
ANIMATION_INTERVAL = 0.4

# §38. The thinking block's furniture. A bar down the left is how chat
# interfaces mark quoted reasoning, and it has to be applied per RENDERED
# row rather than once per block -- which is why Transcript pre-wraps
# instead of letting RichLog soft-wrap.
THINKING_OPEN = "╭ thinking…"
THINKING_BAR = "│ "
THINKING_CLOSE = "╰ …done thinking"
THINKING_INDENT = "  "

# Below this many usable columns nothing is pre-wrapped and the newline
# rule alone decides when a chunk is committable. A transcript that narrow
# has bigger problems than streaming cadence, and an unmeasurable width
# (a bare-built test widget, a widget before mount) reads as 0.
MIN_WRAP_WIDTH = 20

# Batch 112 (TECHNICAL_DEBT 23). How long after the LAST resize event the
# transcript re-lays itself. Dragging a window edge delivers one Resize per
# frame and a replay is O(the whole session), so the redraw is coalesced
# rather than run per event. 0.15s is below the threshold at which a redraw
# reads as a delay and comfortably above a drag's frame interval. Tests
# monkeypatch it to 0 rather than sleeping through it.
REFLOW_DEBOUNCE_S = 0.15

# Batch 55, the slash-command suggestion panel. The two caps are a pair:
# five entries is the list a reader takes in at a glance, eight rows is
# what leaves the transcript readable at the 24-row floor, and at 80
# columns most entries wrap to two rows so the ROW cap is usually the one
# that bites. See SlashSuggest for why the gutters are inside the wrap.
SUGGEST_SEP = " ● "
SUGGEST_ELLIPSIS = "…"
SUGGEST_LEAD = "  "
SUGGEST_CONT = "    "
SUGGEST_MAX_ENTRIES = 5
SUGGEST_MAX_ROWS = 8
SUGGEST_MAX_LINES = 2
SUGGEST_HIGHLIGHT = "reverse"

# Batch 62, the keys the panel spends while it is open. Four of them
# change meaning here and none was written anywhere in the TUI: the
# arrows move the highlight, tab and enter BOTH complete, escape
# dismisses. `enter` is the one that costs something -- it completes
# rather than sends, so a fully typed /help takes two presses, and the
# first changes nothing a reader can see except a trailing space.
#
# `tab/enter` is one item because they are one action: action_submit
# and action_complete both call _complete(). The separator is the
# title's, so the two labels on this box read as one voice.
#
# NO SQUARE BRACKETS. `_BorderTitle.__set__` runs the value through
# `render_str`, so a `[` is markup -- and the getter hands back
# `.markup`, which re-escapes it, so the change-guard below would
# never compare equal and every paint would schedule another.
SUGGEST_HINT_SEP = " · "
SUGGEST_HINT_MOVE = "↑↓ move"
SUGGEST_HINT_REST = ("tab/enter complete", "esc dismiss")

# §41. The inline diff's furniture, owned by the renderer for the same
# reason the thinking bar is: `_entries` keeps the canonical block, so
# /copy hands back a diff rather than a decorated string and a replay
# under a new theme re-derives the painting.
#
# One column deeper than a plain transcript line (five), so the block
# reads as belonging to the `▸ edit` line above it.
DIFF_INDENT = "      "

# A tab is one CELL to Rich and a jump to the next tab stop in the
# terminal, so a tabbed source line would break the padding that
# carries the row's background and leave the rectangle ragged.
# Expanded at render time only -- the stored block keeps the file's
# own bytes.
DIFF_TAB = "    "

_DIFF_ROLES = {
    diffs.CONTEXT: "diff_context",
    diffs.DELETED: "diff_del",
    diffs.ADDED: "diff_add",
    diffs.ELIDED: "diff_context",
}

# The elided-rows notice takes the gutter column rather than a row of
# its own: it is a statement about line numbers, so it belongs where
# the line numbers are.
_ELIDE_GUTTER = "…"

_DIFF_MARKS = {
    diffs.CONTEXT: " ",
    diffs.DELETED: "-",
    diffs.ADDED: "+",
    diffs.ELIDED: " ",
}

# Batch 53. The table's box, and the owner's choice among rich.box's
# presets. A full grid rather than one of the rule-only forms: the
# transcript already draws box characters for a thinking span (╭ │ ╰), so
# the vocabulary is established, and a table is the one construct here
# whose whole point is that a reader can follow a row across several
# columns without losing the line.
TABLE_BOX = box.SQUARE

# Batch 41 (X3). The checklist vocabulary, in ONE place because two
# panels render it and they were already spelling it differently: the
# todo list used `x` for done where the research panel used `x` for a
# finished pass and · for a code stage, so `·` meant
# "not started" in one widget and "already finished" in the other.
#
# Checkboxes rather than punctuation: a reader should not have to
# remember which mark means what, and ☐/☑/☒ carry it in the
# glyph. All three measure ONE CELL under the pinned Rich
# (tests/test_todo.py pins that) -- a two-cell glyph would shear the
# 22-column sidebar on every row it appears in.
MARK_PENDING = "☐"   # U+2610 BALLOT BOX
MARK_DONE = "☑"      # U+2611 BALLOT BOX WITH CHECK
MARK_FAILED = "☒"    # U+2612 BALLOT BOX WITH X

# NOT a fourth checkbox. An item being worked on right now is the one
# state a box cannot express -- an empty box says "nothing has
# happened here", which is exactly what a running pass is not, and
# telling the live pass from the queued ones is the whole job of the
# research panel. It borrows the transcript's own tool marker, so the
# same glyph means "in flight" in both places.
MARK_RUNNING = "▸"

# ROADMAP_v3 §108, the owner's addition: a running row's mark SPINS, in
# every panel that has running rows -- research passes, agent runs and
# background sessions -- so "running" looks the same in all three and a
# row that is still moving is told from one that has stopped by looking.
# Six-dot braille, ONE CELL each under the pinned Rich (tests pin that, as
# they pin the checkboxes'), drawn in place of MARK_RUNNING. With
# `tui.animations` off a panel is never given a frame and draws
# MARK_RUNNING, still.
SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

#: Seconds per spinner frame. One timer drives all three panels (app.py),
#: and only while one of them has a running row.
#:
#: FOUR FRAMES A SECOND, the owner's choice once it was measured (batch
#: 282, the mounted app, three interleaved 8 s rounds): idle 1.8-2.0% of a
#: core, ten frames a second 3.9-8.8%, four 1.8-2.0%. The ten a CLI
#: spinner usually turns at cost up to seven points of a core for as long
#: as anything ran, which is the competition with streaming ROADMAP_v2
#: §16's animation rule exists to refuse; four costs nothing measurable.
SPINNER_INTERVAL = 0.25


def update_sized(widget, body: Text) -> None:
    """`widget.update(body)`, laying the sidebar out again only when the
    widget's size can have changed (ROADMAP_v3 §108).

    MEASURED, with the spinner at ten frames a second: the sidebar's three
    panels redrawn per tick cost 10.6% of a core against 2.2% idle, nearly
    all of it Textual laying the sidebar out again after `update()`. A tick
    changes a glyph and a figure, and almost never a line's width, so the
    SHAPE -- every line's width in cells -- is compared and the layout is
    asked for only when it moved. A line that wraps wraps the same way for
    the same width, so the shape is the size."""
    shape = tuple(cell_len(line) for line in body.plain.splitlines())
    layout = shape != getattr(widget, "_drawn_shape", None)
    widget._drawn_shape = shape
    widget.update(as_content(body), layout=layout)


def running_mark(frame) -> str:
    """A running row's mark: the spinner's `frame`, or MARK_RUNNING for
    None, which is what a panel holds with animations off."""
    if frame is None:
        return MARK_RUNNING
    return SPINNER_FRAMES[int(frame) % len(SPINNER_FRAMES)]

# Also not a checklist state. A zero-LLM stage (Pass 5, gate D1) is
# done the moment it is announced because it made no model call, so it
# has no pending form and no running form to check off -- §26 marked
# it apart from a pass for that reason and this keeps the distinction.
MARK_STAGE = "·"


# Batch 48. Which transcript roles are the CONVERSATION, and which are
# the harness talking about itself. `/copy all` reads neither -- it is a
# superset by decision (#140), and the harness lines are exactly what
# reconstructs what happened -- but `/copy conversation` promises that
# none of them are in it, and that promise needs a list.
#
# An ALLOWLIST, because it fails in the safe direction: a role added
# later is meta until someone classifies it, so the worst a forgotten
# role can do is go missing from `conversation` rather than leak a
# harness line into it. tests/test_themes.py holds both halves against
# MESSAGE_ROLES, so a new role has to be classified rather than land in
# one target or the other by accident.
CONVERSATION_ROLES = frozenset({
    "user", "assistant", "thinking", "tool", "tool_error", "diff",
    "pipeline_tool",
    # ROADMAP_v3 §49 (SS14): a line of a background session's own output,
    # in a session view. CONVERSATION rather than META for `tool_error`'s
    # reason -- it is the far end of a tool call, which is part of the
    # exchange, and the harness is quoting it rather than saying it. Its
    # only home today is the session-view pane, which `/copy` does not
    # read; the classification is what a copy of one WOULD do.
    "output"})

# `pass` and `pass_done` are here rather than above deliberately: a
# ten-pass run's boundaries are progress reporting about the harness,
# not the exchange, so a research run copies as the query, the tool
# lines and the report. `pipeline_tool` is that same call made in the
# other direction: it is the research tool line's own role -- distinct
# from `tool` so it cannot open the turn's label the way a chat tool
# call now can -- and it classifies as CONVERSATION so batch 48's copy
# shape survives the rename unchanged.
META_ROLES = frozenset({
    "system", "warning", "error", "pass", "pass_done", "success",
    # ROADMAP_v3 §49 (SS5). A background session's result, written by the
    # harness to start a turn. The model reads it, but nobody in the
    # conversation SAID it, so /copy conversation leaves it out as it leaves
    # out a routed warning -- and the answer it prompted still copies.
    "wake",
    # Batch 199: the hosted banner's star line. The harness's voice, like
    # the `system` lines around it, so /copy conversation leaves it out.
    "invite"})

# Batch 65 (TECHNICAL_DEBT 16). The lines whose URLs are armed for
# ctrl+click, beside the two sets above for their reason: which roles a
# rule is true of is a list, and a list that lives at its one use site
# is a list nothing can check.
#
# These three are what a model's tool CALL or its failure produced --
# `▸ fetch_url  https://…` is where a URL most obviously appears, and it
# was the one place inert while the same URL in prose was not. The
# harness's own voice (`system`, `error`, `warning`) is deliberately
# absent: those lines are written here, not by a model, and nothing has
# reported wanting to click one.
#
# They take the LINKS-ONLY scanner, never the prose grammar. A tool
# line is a digest, and `markdown.link_spans` says at length what the
# full grammar does to one.
#
# Batch 199 adds `invite`, the hosted banner's star line, by the owner's
# choice: the one line the harness writes so that it is clicked. Same
# links-only scanner; `system`, `error` and `warning` stay unarmed.
LINKED_ROLES = frozenset({"tool", "pipeline_tool", "tool_error", "invite"})


class RavenPanel(Static):
    """Corner raven: what the harness is doing right now.

    `still_when_idle` (ROADMAP_v3 §79, batch 168) is for a hosted session,
    whose screen is relayed to a browser. There the idle blink was the whole
    of what a silent tab received -- 6.9 KB/s, five packets a second,
    measured through the bridge -- and the bridge counts a session's output
    as activity, so the 20-minute idle limit could never fire and an
    abandoned tab held its slot for the full two-hour lifetime. Idle, the
    raven draws its first frame and its timer stays paused; every other
    state animates as before, and a pause the app asked for (a token
    stream) is never undone by a state change. A local install keeps the
    blink.
    """

    # NOT always_update=True. Every token_delta reassigns state to
    # THINKING, so always_update fired watch_state once per token for the
    # whole stream -- resetting the frame, calling Static.update() and
    # re-pausing the timer -- which is exactly the per-token redraw loop
    # pause_animation exists to eliminate. Genuine transitions still fire.
    state = reactive(ravens.IDLE)

    def __init__(self, animations: bool = True, still_when_idle: bool = False,
                 **kwargs):
        super().__init__(**kwargs)
        self._animations = animations
        self._still_when_idle = still_when_idle
        self._held = False  # the app paused it, for a token stream
        self._frame = 0
        self._timer = None

    def on_mount(self) -> None:
        if self._animations:
            self._timer = self.set_interval(ANIMATION_INTERVAL, self._advance)
            self._hold_still_if_idle()
        self._render_state()

    def _advance(self) -> None:
        # Batch 200. A tick can arrive while this panel holds its timer
        # paused. Textual's timer task waits on an asyncio.Event, resume()
        # releases it, and a pause() before the task runs clears the event
        # but cannot recall the release. The app does exactly that at a
        # turn's end -- resume_animation(), then IDLE -- so a stream that
        # held the raven past one interval let a tick through after
        # watch_state had reset the frame, and a hosted raven sat still
        # with its eye shut. Both conditions are the ones under which this
        # panel pauses the timer, so a tick that meets either is stale.
        if self._held or self._idle_and_still():
            return
        self._frame += 1
        self._render_state()

    def watch_state(self) -> None:
        self._frame = 0
        self._render_state()
        self._hold_still_if_idle()

    def _idle_and_still(self) -> bool:
        return self._still_when_idle and self.state is ravens.IDLE

    def _hold_still_if_idle(self) -> None:
        if self._timer is None or not self._still_when_idle:
            return
        if self._idle_and_still():
            self._timer.pause()
        elif not self._held:
            self._timer.resume()

    def _render_state(self) -> None:
        frames = self.state.frames
        art = frames[self._frame % len(frames)] if self._animations else frames[0]
        self.update(f"{art}\n{self.state.label}")

    def pause_animation(self) -> None:
        """Called while a token stream is active. Idempotent."""
        self._held = True
        if self._timer is not None:
            self._timer.pause()

    def resume_animation(self) -> None:
        self._held = False
        if self._timer is not None and not self._idle_and_still():
            self._timer.resume()


class ThinkingIndicator(Static):
    """The collapsed form of a thinking span (§38 O8), for
    `tui.show_thinking: false`.

    A Static rather than a transcript line, because RichLog cannot rewrite
    a row it has drawn and an ellipsis that does not move is not an
    indicator. Docked directly under the transcript, so it reads as the
    bottom of the conversation rather than as sidebar furniture.

    `tui.animations` is honoured (RavenPanel's rule): with animations off
    it renders the last frame, static. The timer is created PAUSED and
    resumed only while a span is live -- a 0.4s tick against a hidden
    widget is exactly the idle redraw loop RavenPanel.pause_animation
    exists to avoid.
    """

    FRAMES = ("thinking.", "thinking..", "thinking...")

    def __init__(self, animations: bool = True, **kwargs):
        super().__init__(**kwargs)
        self._animations = animations
        self._frame = 0
        self._timer = None
        self.display = False

    def on_mount(self) -> None:
        if self._animations:
            self._timer = self.set_interval(ANIMATION_INTERVAL, self._advance)
            self._timer.pause()

    def _advance(self) -> None:
        self._frame = (self._frame + 1) % len(self.FRAMES)
        self._redraw()

    def _redraw(self) -> None:
        # Same guard as Transcript._styles: self.app RAISES outside a
        # running app, and this widget is built bare in the suite.
        try:
            style = themes.styles_for(self.app).get("thinking", "")
        except Exception:  # noqa: BLE001 -- no running app; render unstyled
            style = ""
        frame = self.FRAMES[self._frame] if self._animations else self.FRAMES[-1]
        self.update(as_content(Text(f"{THINKING_INDENT}{frame}", style)))

    def start(self) -> None:
        """Idempotent -- called on every thinking delta."""
        if self.display:
            return
        self._frame = 0
        self.display = True
        self._redraw()
        if self._timer is not None:
            self._timer.resume()

    def stop(self) -> None:
        """Idempotent -- called by every non-thinking event."""
        if self._timer is not None:
            self._timer.pause()
        self.display = False
        self.update("")


class EffortRaven(Static):
    """One-line raven showing the current reasoning-effort level."""

    effort = reactive(None, always_update=True)

    def watch_effort(self) -> None:
        self.update(ravens.effort_raven(self.effort))


class PostureBadge(Static):
    """Which shipped protections are OFF, shown for the whole session.

    §40 (UN3). The startup banner scrolls away; a posture does not. The
    case this exists for is not the researcher who just typed a flag --
    it is the user who set `ALLOW_INSECURE_SANDBOX_FALLBACK` months ago
    and forgot, or who inherited a config.yaml from somewhere. Neither of
    them reads app.log.

    Hidden when the posture is the shipped one, GoalBanner-style, so it
    costs no sidebar rows in the case that needs nothing said. It takes
    the lines rather than reading the posture itself, because
    `Posture.unsafe_reasons()` is the single source all three surfaces
    share and a widget that re-derived the question would be the second.
    """

    def __init__(self, reasons: list[tuple[str, str]], **kwargs) -> None:
        super().__init__(**kwargs)
        self._reasons = list(reasons)

    def on_mount(self) -> None:
        if not self._reasons:
            self.display = False
            return
        # The full sentences live in the banner and the log; the sidebar
        # is twenty columns, so this shows the LABEL half of each pair.
        # `unsafe_reasons()` carries both for exactly this reason -- a
        # second method deriving short names would put the conditions in
        # two places, and the raw constant name (31 characters for
        # ALLOW_INSECURE_SANDBOX_FALLBACK) wraps mid-identifier here.
        # No `style=` here, and that is §26's rule (#116) rather than an
        # oversight: a widget must not paint a literal, because half the
        # shipped themes disagree with any ANSI slot it could pick. The
        # colour and the weight come from `#posture-badge` in app.tcss,
        # which resolves `$error` against the ACTIVE theme -- so this
        # badge recolours with `/theme` like everything else.
        body = Text("!! REDUCED SECURITY\n")
        for label, _detail in self._reasons:
            body.append("- " + label + "\n")
        self.update(as_content(body))
        self.display = True


class PresetBadge(Static):
    """Which preset this launch runs (ROADMAP_v3 §141, CP7).

    PostureBadge's shape and its reason: a sidebar line for the whole
    session, hidden for the shipped default, taking its lines from
    `core.presets.badge_lines` rather than working the state out itself.
    Kept apart from PostureBadge because the two say different things: that
    one is protections OFF, in `$error`, and hardened turns protections on.
    """

    def __init__(self, lines: list, **kwargs) -> None:
        super().__init__(**kwargs)
        self._lines = list(lines)

    def on_mount(self) -> None:
        if not self._lines:
            self.display = False
            return
        self.update(as_content(Text("\n".join(self._lines) + "\n")))
        self.display = True


class SshTargetLine(Static):
    """Where SSH commands go, while the SSH backend is on (ROADMAP_v3 §149,
    ST8, ST24).

    Its own line under the posture badge, the owner's choice, rather than a
    word in that badge: the badge is drawn once, for a posture frozen at
    launch, and the target moves whenever `/ssh` switches -- so this one is
    redrawn, by `show`, after every change `/ssh` writes. It takes the
    label rather than reading the backend itself, PostureBadge's rule:
    `sandbox.ssh_target_status` is the one source the launch line shares.
    Hidden while the backend is off.
    """

    def __init__(self, label: str = "", **kwargs) -> None:
        super().__init__(**kwargs)
        self._label = label

    def on_mount(self) -> None:
        self.show(self._label)

    def show(self, label: str) -> None:
        self._label = label
        if not label:
            self.display = False
            return
        self.update(as_content(Text(label)))
        self.display = True


class UsageLine(Static):
    """Session usage, batch 27 (#4): billed-since-resume and the thread's
    current context size, one sidebar line.

    TWO DIFFERENT INSTRUMENTS, labelled so nobody repeats item 9's
    misreading. `ctx` is the provider's own count of what the last call
    was SENT -- the size figure compaction acts on. `billed` accumulates
    every input+output on this thread since it was (re)opened in this
    session; it grows quadratically in a tool-using turn because that is
    what the provider charges, and it is deliberately NOT persisted
    (memory.record_billed for that decision). Neither figure is a price.

    Hidden until the first turn puts numbers behind it, GoalBanner-style.
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.display = False
        self._last = None

    def _styles(self) -> dict:
        # TodoPanel/Transcript shape (#116): resolve per draw against the
        # active theme; bare-built widgets render unstyled.
        try:
            app = self.app
        except Exception:  # noqa: BLE001 -- no running app; render unstyled
            return {}
        return themes.styles_for(app)

    def _reset(self) -> None:
        """A thread switch: hide until the new thread's first turn.
        Session billing restarts at zero by construction; showing the
        PREVIOUS thread's totals here would be §27's stale-state bug in
        miniature."""
        self._last = None
        self.display = False
        self.update("")

    def update_usage(self, billed: int, ctx: int,
                     ceiling: int = 0, overridden: bool = False,
                     window: int = 0, estimated: bool = False) -> None:
        """`ceiling` is the compaction trigger this thread is measured
        against and `window` is the model's actual context limit.
        `overridden` marks the trigger with a `*` when a session /trigger
        set it -- ephemeral state that changes when compaction fires should
        not be invisible, which is the same rule M14 states for injected
        memories.

        THE DENOMINATOR IS THE WINDOW SINCE BATCH 119, and the trigger is
        annotated beside it. It used to be the trigger alone, which was
        defensible -- that is the number `ctx` is compared against, and the
        line existed to give `ctx` a scale -- and was still the wrong
        choice, because a denominator is read as a LIMIT. `ctx 230k/223k`
        says "over budget" about a thread with 32k of window left, and the
        window appeared nowhere in the TUI but `/window`. An owner read that
        line and concluded the harness treats the window and the trigger as
        one value; the blocked-compaction notice saying "Context is full"
        was the other half, and batch 119 corrects both.

        All three are optional so a caller with no threshold to hand still
        gets the batch-27 two-instrument line unchanged.

        `estimated` (ROADMAP_v3 §128, CX1) marks a `ctx` no call has
        measured: right after a fold, or after a provider reported no
        usage. `~` before it and `, estimated` after the scale, so a figure
        that did not move after a compaction can no longer be read as one
        that did not go through.
        """
        key = (billed, ctx, ceiling, overridden, window, estimated)
        if key == self._last or not (billed or ctx):
            # Change-guard: on_loop_event fires per token delta during a
            # stream; both figures only move at step boundaries, so this
            # makes per-event calls nearly free.
            return
        self._last = key

        self.display = True
        mark = "*" if overridden else ""
        if window:
            # The limit as the scale, the fold point named as what it is.
            scale = f"/{short_count(window)}"
            scale += f" (fold {short_count(ceiling)}{mark})" if ceiling else ""
        elif ceiling:
            # No window resolved -- context_limit() always answers, so this
            # is the bare-built widget and the pre-batch-119 callers that
            # pass four arguments. The old shape exactly, rather than a
            # blank scale, because a trigger is still better than nothing.
            scale = f"/{short_count(ceiling)}{mark}"
        else:
            scale = ""
        # `system` is the harness-talking-about-itself role -- the right
        # meaning for a usage line, and the palette route the batch-26
        # guard test demands (it caught this line as a literal within one
        # commit of the widget existing).
        # ROADMAP_v3 §97 (UF3): every figure here through the one k/M/B
        # formatter, so `billed` past a million reads `1.2M`, not `1200k`.
        approx, note = ("~", ", estimated") if estimated else ("", "")
        self.update(as_content(
            Text(f"usage · ctx {approx}{short_count(ctx)}{scale}{note} · "
                 f"billed {short_count(billed)}",
                 style=self._styles().get("system", ""))))


class NetworkLine(Static):
    """ROADMAP_v3 §53 (IO13): each network meter that is on, one line
    under the usage line -- `net · tools 1.2M/500M · per 24 h`.

    HIDDEN WHILE EVERY METER IS OFF, which is the shipped state, so a
    harness with no limit set shows nothing for a feature it is not using.

    MACHINE-WIDE, NOT PER THREAD, and so never reset on a thread switch the
    way UsageLine is: the ledger counts every harness process, and a new
    thread has not spent less of the allowance.

    The text is `_net_common.sidebar_text`'s, so this and `/network` cannot
    disagree about what a figure means; this widget decides only colour.
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.display = False
        self._last = None

    def _styles(self) -> dict:
        try:
            app = self.app
        except Exception:  # noqa: BLE001 -- no running app; render unstyled
            return {}
        return themes.styles_for(app)

    def update_meters(self, states: list) -> None:
        from tools.builtin import _net_common

        text = _net_common.sidebar_text(states)
        full = any(state.full for state in states)
        key = (text, full)
        if key == self._last:
            return
        self._last = key
        if text is None:
            self.display = False
            self.update("")
            return
        self.display = True
        # `warning` when a meter is full: the one state here that changes
        # what the harness will do next.
        role = "warning" if full else "system"
        self.update(as_content(
            Text(text, style=self._styles().get(role, ""))))


class GoalBanner(Static):
    """Persistent-objective banner (§18 goal mode). Hidden when the
    thread has no goal; a one-line reminder of what the session is
    oriented toward, fed by app.py from ConversationThread.extra_data."""

    goal = reactive(None, always_update=True)

    def _styles(self) -> dict:
        # TodoPanel's shape, and Transcript._styles' guard: resolved per
        # update rather than cached, and bare-built test widgets render
        # unstyled rather than raising (self.app raises NoActiveAppError).
        try:
            app = self.app
        except Exception:  # noqa: BLE001 -- no running app; render unstyled
            return {}
        return themes.styles_for(app)

    def watch_goal(self) -> None:
        if self.goal:
            self.display = True
            # The palette, not a literal (#116): `warning` is one of the
            # three theme-invariant roles, so the hue means the same thing
            # on every theme. The WEIGHT is carried by the role itself
            # since batch 41 (X2) -- this used to compose `bold {colour}`
            # over a plain hue, which now yields "bold bold #d9a441" and
            # is the second place a weight would be decided. Guarded still,
            # because a bare-built widget has no styles dict at all.
            style = self._styles().get("warning", "") or "bold"
            self.update(as_content(Text(f"goal  {self.goal}", style=style)))
        else:
            self.display = False
            self.update("")


class TodoPanel(Static):
    """The model's checklist for this thread (ROADMAP_v2 §23 slice 2, AC4).

    GoalBanner's reactive-and-hide shape rather than ResearchProgress's
    one-way reveal, because a todo list EMPTIES as well as fills: clearing
    it must take the panel away again, and `display = True` set once cannot.

    Re-rendered from an EVENT, never polled (§23 AC4). app.py sets `todos` when
    a `todo_changed` notice arrives, reading the list from thread state --
    the event says when, the thread says what. That split is why this widget
    holds no authoritative copy of anything: the panel cannot disagree with
    the conversation about what the list is.

    Statuses are mapped with a local table defaulting to the pending marker,
    so a list persisted under an older vocabulary renders rather than
    raising. Same instinct as storage.py keeping THREAD_KIND_* a plain string
    -- and the reason this file still imports nothing from core/ or config.
    """

    MARKERS = {"completed": MARK_DONE,
               "in_progress": MARK_RUNNING,
               "pending": MARK_PENDING}

    # A window, for ResearchProgress's reason: a Static does not scroll
    # itself to the bottom, so an unbounded list would push the newest item
    # out of view -- the opposite of the problem being solved. The window is
    # the ONLY bound since batch 59; the `max-height` beside it in the
    # stylesheet was clipping, not scrolling.
    ROWS = 12

    todos = reactive(None, always_update=True)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        # EXPLICIT, not left to the watcher. A reactive's watch method does
        # not fire for its initial value, so without this the panel is a
        # visible empty box until something first sets `todos` -- which on
        # a fresh thread may be never. ResearchProgress does the same for
        # the same reason; GoalBanner gets away without it only because
        # app.py refreshes it during on_mount.
        self.display = False

    def _styles(self) -> dict:
        try:
            app = self.app
        except Exception:  # noqa: BLE001 -- see Transcript._styles
            return {}
        return themes.styles_for(app)

    def watch_todos(self) -> None:
        items = self.todos or []
        if not items:
            self.display = False
            self.update("")
            return

        styles = self._styles()
        done = sum(1 for i in items if i.get("status") == "completed")
        body = Text()
        body.append(f"todo {done}/{len(items)}\n\n")
        for item in items[-self.ROWS:]:
            status = item.get("status", "pending")
            marker = self.MARKERS.get(status, self.MARKERS["pending"])
            # Only the three theme-invariant roles are safe across all eight
            # themes (tui/themes.py), so a completed item uses `success` and
            # everything else stays unstyled rather than reaching for a hue
            # that means something different in half the palettes.
            role = "success" if status == "completed" else ""
            body.append(f"{marker} {item.get('content', '')}\n",
                        styles.get(role, "") if role else "")
        if len(items) > self.ROWS:
            body.append(f"(+{len(items) - self.ROWS} earlier)\n",
                        styles.get("system", ""))
        self.display = True
        self.update(as_content(body))


#: How often the viewer re-reads a thread whose run is still going.
#: A second is slow enough to cost nothing on a database this size and
#: fast enough that watching a subagent work does not feel like
#: refreshing a page. The timer only exists while the viewed run is
#: live, so an idle session pays nothing.
THREAD_VIEW_POLL_S = 1.0

#: Between crumb segments. A single glyph, so the trail reads as one
#: line rather than a path someone could mistake for a filename.
CRUMB_SEPARATOR = "  \u203a  "


def meta_style(style, key: str, value):
    """`style`, carrying `value` under `key` as click metadata.

    The mechanism half of `armed_style`, split out by ROADMAP_v3 §49
    (SS14) when the session panel needed the same thing with a different
    key. Two keys rather than one, because the click handlers on the
    other side ask different questions of the answer -- see
    `Transcript.on_click`, which has kept `url` and a pane target apart
    since batch 58 for exactly this reason.
    """
    if value is None:
        return style
    return Style.parse(style or "") + Style(meta={key: str(value)})


def armed_style(style, thread_id):
    """`style`, carrying `thread_id` as click metadata (§47).

    Returns the bare style unchanged when there is no thread, so a run
    whose thread does not exist yet -- the window between `enter` and
    `bind` -- draws identically and simply answers nothing when
    clicked. Arming it anyway and failing on the click would be a lie
    told to save nobody any time.

    ONE FUNCTION for the panel and the crumb, because they are the same
    affordance in two places and a second copy is how the two would
    come to disagree about what a click reads.

    `str()` because a thread id is a UUID and metadata crosses into a
    handler that looks it up as text.
    """
    return meta_style(style, "agent_thread", thread_id)


class CallSelected(Message):
    """Someone ctrl+clicked a tool line that opens something (§47,
    widened by ROADMAP_v3 §49 SS14).

    Carries the CALL id, not a thread or a session id, because the
    transcript does not have one: the line is drawn when the call
    starts, and neither the child's thread nor the session's final
    state exists yet. Resolution happens at PRESS time in the app,
    which is what lets a line drawn before its run existed still open
    it.

    `kind` is `OPENS_THREAD` or `OPENS_SESSION`, as the registry
    answered at draw time. IT TRAVELS WITH THE ID rather than being
    re-derived from the tool name here, because the transcript does not
    keep the tool name either -- a line is text and metadata by the
    time anyone can click it -- and asking again on the other side
    would be the second copy §47 spent a declaration to avoid.

    This was `SpawnSelected` until batch 98, when a second kind of
    target made the name a lie.
    """

    def __init__(self, kind: str, call_id: str) -> None:
        self.kind = kind
        self.call_id = call_id
        super().__init__()


class SessionSelected(Message):
    """Someone clicked a row of the session panel (ROADMAP_v3 §49,
    SS14).

    Carries the SESSION id directly, and that is the difference from
    `CallSelected`: the panel draws only sessions that exist, so there
    is nothing to resolve later. The same split `ThreadSelected` and
    `SpawnSelected` have had since §47, one subject over.
    """

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        super().__init__()


class ThreadSelected(Message):
    """Someone clicked a row that names a thread (§47).

    A MESSAGE, not a call into the app. The panel and the crumb know
    which thread a row is about and nothing else -- what opening one
    means is the app's question, and a widget reaching into `self.app`
    to answer it would put half of that decision here.

    Carries the id as TEXT, because that is what came back out of style
    metadata; the app parses it once, where it also decides what an
    unparseable one means.
    """

    def __init__(self, thread_id: str) -> None:
        self.thread_id = thread_id
        super().__init__()


def _clicked_meta(widget, event, key: str):
    """The value stored under `key` at a click's position, or None.

    METADATA, NEVER ARITHMETIC. Computing a row index from `event.y`
    would need a second copy of the widget's layout, and that copy
    would already be wrong: `#agent-panel` has `padding-top: 1`, so the
    Nth content line sits at y = N+1. `get_style_at` asks the widget
    that drew the row, which cannot disagree with itself.
    """
    style = widget.get_style_at(event.x, event.y)
    return (getattr(style, "meta", None) or {}).get(key)


def _clicked_thread(widget, event):
    """The thread id under a click, or None (§47)."""
    return _clicked_meta(widget, event, "agent_thread")


@dataclass(frozen=True)
class AgentRow:
    """One row of the agent panel: a run, and where to find it (§47).

    Batch 59 drew rows from `(name, depth)` tuples, which cannot name a
    RUN -- two spawns of `explore` at one depth produce the same tuple,
    which is why the sink had to remove rows by last match and hope.

    `thread_id` is None between `enter` and `bind`: the span opens
    before its run creates a thread, so for the first instants a row
    describes a run that has no address yet. An unbound row simply
    carries no metadata, which is the honest drawing of "there is
    nothing to open yet" -- and the window is short enough that the
    alternative, arming it and failing on the click, would be a lie
    told to save nobody any time.

    Lives here rather than in tui/app.py because the panel is what
    draws it and app.py already imports this module; the reverse would
    close an import cycle.
    """
    name: str
    depth: int
    span_id: str = ""
    thread_id: object = None
    # §47. WHICH tool call started this run, so the app can pair the
    # transcript's `▸ spawn_subagent` line with the thread bound to
    # this row -- and the line becomes openable while the run is
    # still going, rather than only once its result comes back.
    call_id: object = None
    # §47 slice 8. WHOSE child this run is, carried from AgentSpan so the
    # panel can order rows by lineage instead of by arrival.
    #
    # It was not needed while one agent ran at a time: a stack arrives in
    # the only order it can be in, so indenting by depth drew the chain
    # correctly for free. With peers it does not. Two children of one turn
    # each spawning a grandchild can arrive A, B, A's child, B's child --
    # and depth alone then draws A's child hanging off B, which is a
    # LINEAGE THE PANEL INVENTED. Wrong rather than missing, which is the
    # harder kind to notice.
    parent_id: object = None
    # ROADMAP_v3 §108 (PW4). `running` for a row on the stack; `done` or
    # `failed` for a finished subagent the panel keeps under it, as the
    # session panel keeps finished sessions. `done` is a run that returned
    # an answer; `failed` one that raised.
    status: str = "running"


def lineage_rows(rows) -> list:
    """`[(row, level)]` depth-first, every child immediately under its
    own parent, at the column its own lineage puts it in.

    §47 SLICE 8. The panel indents, so what sits ABOVE a row is what a
    reader takes to be its parent. While one agent ran at a time arrival
    order guaranteed that reading: a stack can only arrive
    outermost-first. Peers break it -- two children of one turn each
    spawning a grandchild can arrive A, B, A's child, B's child, and
    drawing that in order puts A's child under B. The panel would be
    inventing a lineage, which is worse than omitting one.

    THE LEVEL IS THE DEEPER OF THE WALK AND `AgentRow.depth`, which are
    two different questions however often they agree. `depth` is
    ToolContext.subagent_depth -- the number C3 BOUNDS, about how many
    spawns deep a run is. The walk is where the row sits in the parent
    chain THIS stack contains. Each is a lower bound on how nested the run
    is, so the honest column is the larger, and the two ways they part are
    both real:

      * The walk knows more where a span added a display level without
        adding a spawn level. A research pass opens its span at
        `context_depth + 1` and hands the same context down, so a subagent
        it spawns reports depth 1 as well and drew level with its own
        parent; `/init`'s initializer is the same shape. Taking the walk
        fixes every instance at once and leaves the spawn bound alone --
        bumping the pass's context would have spent one level of what a
        pass may spawn on a rendering fix.
      * The row knows more where its parent is not in the stack at all.
        `parent_id` is None for a genuine top-level span AND for a row
        that never recorded one, and a depth above 1 is what tells them
        apart, since a run two spawns deep has a parent by construction.

    A top-level span is level 1, so the ordinary case draws exactly where
    it drew before: a chat turn's spawn at depth 1 is also at level 1.

    Ordered here rather than sorted in the sink for the reason the sink
    keeps its own stack: enter/exit pairing is the sink's business and
    what the rows MEAN on screen is this widget's. It is also why this
    takes rows and returns them rather than mutating anything. PUBLIC,
    unlike the module's other helpers, because two surfaces draw this
    same list -- the panel and §47's ctrl+g picker, which is a screen
    rather than a widget. The picker indented by `depth` in ARRIVAL order
    and invented the lineage this function exists to prevent, in the one
    case slice 8 made ordinary.

    ORPHANS ARE DRAWN, at the end. A row whose parent is not in the stack
    cannot happen through `span()` -- a child's span opens inside its
    parent's frame, so parents always outlive children -- so this is the
    defensive half, covering a hand-built row and a stack observed
    mid-tear-down. Dropping them would make the panel lie by omission
    instead.

    The `seen` set is what makes a cycle terminate rather than hang, which
    is the same guard ThreadCrumb's walk carries and for the same reason:
    a row's parent is data, and data can be wrong in ways that recursion
    turns into a wedged UI rather than a visible mistake.

    IT KEYS ON ROW IDENTITY, NOT ON `span_id`, and that is not fussiness.
    `AgentRow.span_id` defaults to `""`, so every hand-built row shares
    one -- and a set of span ids would treat the second such row as
    already drawn and silently DROP it. Live rows always carry a real id,
    so this would have been invisible in the app and wrong in every test
    that builds rows directly, which `tests/BREAKING_CHANGES.md` already
    warns is a thing tests here do. Identity is unique by construction,
    which is the property the guard actually needs.
    """
    by_parent: dict = {}
    for row in rows:
        by_parent.setdefault(row.parent_id, []).append(row)

    seen: set = set()
    ordered: list = []

    def walk(parent, level: int) -> None:
        for row in by_parent.get(parent, []):
            if id(row) in seen:
                continue
            seen.add(id(row))
            # THE DEEPER OF THE TWO ANSWERS, because both are LOWER BOUNDS
            # on how nested this run is and neither may be under-drawn.
            # The walk knows the lineage this stack contains; the row knows
            # how many spawns deep it is. Where they differ, one of them is
            # missing something:
            #
            #   level > depth -- a span that added a display level without
            #     adding a spawn level. A research pass and the subagent it
            #     spawned both report depth 1, so only the walk tells them
            #     apart.
            #   depth > level -- a run whose parent is not in this stack.
            #     `parent_id` is None both for a genuine top-level span and
            #     for a row that never recorded one, and a depth above 1
            #     settles which: a run two spawns deep HAS a parent, so an
            #     absent one is missing rather than nonexistent. That is
            #     the orphan case below reached through a null instead of a
            #     dangling id, and drawing it at level 1 would claim it is
            #     a child of the conversation.
            drawn = max(level, row.depth)
            ordered.append((row, drawn))
            # Only a row with a real id can have children. Recursing on
            # `""` would look up the bucket every defaulted row shares.
            #
            # ONE IN FROM WHERE THE PARENT WAS DRAWN, not from the walk's
            # own count, so a chain always steps in. Pass the walk level
            # instead and a parent bumped out by its own depth ends up
            # level with its child, which is the invented lineage this
            # function exists to prevent, one row along.
            if row.span_id:
                walk(row.span_id, drawn + 1)

    # Depth is bounded by SUBAGENT_MAX_DEPTH, so the recursion is too.
    walk(None, 1)
    for row in rows:
        if id(row) not in seen:
            seen.add(id(row))
            # An ORPHAN has no walk position, so its own depth is the only
            # answer available -- floored at 1 for the reason the panel
            # floors it, and the honest drawing of "somewhere below the
            # root, we cannot say where".
            ordered.append((row, max(row.depth, 1)))
    return ordered


class AgentPanel(Static):
    """Who is running, and how deep (batch 59).

    A TREE SINCE §47 SLICE 8, AND IT USED TO BE A STACK. This docstring
    said "A STACK, NEVER A LIST OF PEERS, and that is a fact about the
    harness rather than a rendering choice", because it was: core/loop.py
    dispatched tool calls in a plain `for` loop and spawn_subagent BLOCKED
    on the child run, so there was never a second agent alongside the
    first. It finished "a flat list would claim a concurrency this harness
    does not have". NA9 gave it that concurrency, so both sentences went.

    What replaces them is smaller than it sounds, because slice 2 built the
    data model as a tree ON PURPOSE against this day. Rows still indent by
    `depth`, bounded by config.SUBAGENT_MAX_DEPTH, and peers at one depth
    now legitimately share a column. The one thing that had to change is
    the ORDER: arrival order and lineage order were the same thing for a
    stack and are not for a tree. See `lineage_rows`.

    Fed from core/agent_activity.py through app.py, never polled -- the
    same split TodoPanel keeps: the sink says when, and this widget holds
    no authoritative copy of anything.

    Hidden when it has nothing to say, GoalBanner-style: the sidebar is
    twenty columns wide and its rows are contested, so `default` with an
    empty stack costs nothing rather than a permanent row saying so.

    §47 ARMS EACH ROW WITH THE THREAD IT STANDS FOR, as style metadata
    -- the mechanism batch 58 built for URLs, reused rather than
    re-derived. Metadata rather than arithmetic on the click's y: the
    row heights, the blank line and the header are this widget's own
    layout, and a second copy of them at the click site would be free
    to disagree with the first.
    """

    # 22-column box, less a border column and a padding column each side.
    # MEASURED, not derived from the `width: 22` in the stylesheet: the
    # border is easy to forget and the answer is 19, dropping to 18 while
    # the sidebar's scrollbar is up. The narrow case is the one to lay out
    # against, since a row that fits 18 fits 19.
    WIDTH = 18

    # Two spaces per level, so depth 2 costs four columns of the eighteen.
    INDENT = 2

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._agent = None
        self._stack: list = []
        self._root = None
        # §108 (PW4): finished subagents, newest first, already capped.
        self._finished: list = []
        # §108: the spinner frame, or None for the still mark.
        self._frame = None
        # Explicit, for TodoPanel's reason: a widget that renders nothing
        # yet must not be a visible empty box before its first update.
        self.display = False

    def _styles(self) -> dict:
        try:
            app = self.app
        except Exception:  # noqa: BLE001 -- see Transcript._styles
            return {}
        return themes.styles_for(app)

    def show(self, agent_name, stack, root_thread=None,
             finished=()) -> None:
        """Draw the active agent and the spans currently open under it.

        `agent_name` is None when no /agent switch is active. `stack` is a
        list of AgentRow, outermost first. `root_thread` is the id of the
        conversation the root row stands for, or None before there is
        one -- a session that has not had a turn yet has no thread, and
        the panel must not be what creates one.

        `finished` (ROADMAP_v3 §108, PW4) is the subagents that have ended,
        newest first and already capped, each AgentRow carrying its
        `status`. They are drawn under the running tree, one level in,
        marked as the session panel marks sessions, and open on a click
        like any row. A run used to leave the panel the moment it ended, so
        which subagents had finished, and how, could not be seen at all.
        """
        self._agent = agent_name
        self._stack = list(stack)
        self._root = root_thread
        self._finished = list(finished)
        self._redraw()

    def tick(self, frame) -> None:
        """The spinner moved (§108). Redrawn only while a row is running:
        a still panel is not repainted ten times a second."""
        self._frame = frame
        if self._stack:
            self._redraw()

    def restyle(self) -> None:
        """Re-render under the current theme (#183), like ResearchProgress."""
        self._redraw()

    #: Shared with SessionPanel, which fits the same box to the same
    #: width -- a staticmethod on the class that measured the box,
    #: rather than a second copy of the ellipsis rule.
    @staticmethod
    def _fit(text: str, width: int) -> str:
        """Truncate to `width` cells, with an ellipsis when it bites.

        Appended by hand rather than through `Text.truncate()`, which
        batch 55 measured doing nothing on a wrapped line -- and the rows
        here are `no_wrap`, so an overlong one would be cropped invisibly
        instead. `pipeline-reviewer` is seventeen characters and reaches
        this at every depth below the root.

        Cells, which the docstring always said and `len` did not measure
        (#224, batch 214): ten double-width characters passed an 18-cell
        box whole and drew 20 cells. A glyph that would straddle the
        ellipsis is dropped rather than split.
        """
        if width <= 0:
            return ""
        if cell_len(text) <= width:
            return text
        if width == 1:
            return "\u2026"
        kept, cells = [], 0
        for char in text:
            cells += cell_len(char)
            if cells > width - 1:
                break
            kept.append(char)
        return "".join(kept) + "\u2026"

    #: Shared with ThreadCrumb -- see armed_style.
    _armed = staticmethod(armed_style)

    def on_click(self, event) -> None:
        """Open the run this row is about.

        A PLAIN CLICK, unlike the transcript's ctrl+click, and the
        asymmetry is caused by text selection existing in one place and
        not the other. A sidebar row is a control; dragging across it
        selects nothing, so there is no gesture to dodge.

        A click on a row with no thread does nothing at all -- not even
        a message -- so an unbound run and the header are the same
        silence.
        """
        thread_id = _clicked_thread(self, event)
        if thread_id:
            self.post_message(ThreadSelected(thread_id))

    def _redraw(self) -> None:
        if self._agent is None and not self._stack and not self._finished:
            self.display = False
            self.update("")
            self._drawn_shape = None
            return

        styles = self._styles()
        body = Text()
        body.append("agent\n\n")
        # The root row is drawn whenever anything is: the indented rows
        # below hang off it, and a spawn under no /agent switch would
        # otherwise start at column two with nothing above it.
        # `assistant_label`, not a raw "accent" key -- role_styles has no
        # such role, so that lookup would silently return "" and /theme
        # would never reach this row. Bold accent is the IDENTITY role,
        # which is exactly what "which agent is answering" is; the spans
        # below take plain `tool` accent, so the root reads as the heavier
        # of the two without introducing a second hue.
        body.append(
            self._fit(self._agent or "default", self.WIDTH) + "\n",
            # The root row stands for the conversation itself, so it is
            # armed like any other -- "back to the main agent" is then a
            # click rather than a special case somebody has to remember.
            self._armed(styles.get("assistant_label", ""), self._root))
        for row, level in lineage_rows(self._stack):
            # THE WALK'S LEVEL, not `row.depth`. The two agree for a chat
            # turn's spawns and part company wherever a span adds a display
            # level without adding a spawn level -- a research pass and its
            # own subagent both report depth 1, and drawing that put a
            # child level with its parent. See `lineage_rows`.
            #
            # It is never 0, so a span cannot collide with the root row.
            # That floor USED to be spelled `max(depth, 1)` and its reason
            # USED to be "two rows at column zero would say two agents are
            # running, which is the one thing this panel must never
            # claim". Slice 8 makes that claim true, and peers sharing a
            # column is now the point. What survives is the narrower half:
            # the root row stands for the CONVERSATION, and a span drawn
            # level with it would read as a second conversation rather
            # than as a run inside this one.
            pad = " " * (self.INDENT * level)
            room = self.WIDTH - len(pad) - 2      # the marker and its space
            body.append(
                f"{pad}{running_mark(self._frame)} "
                f"{self._fit(row.name, room)}\n",
                self._armed(styles.get("tool", ""), row.thread_id))
        # §108 (PW4). Under the running tree, ONE LEVEL IN and in the order
        # they ended: a finished run's parent may be finished too, or still
        # running above, and drawing it in a lineage it no longer has a
        # place in would invent one. The marks are SessionPanel's.
        for row in self._finished:
            mark, role = SessionPanel.STATUS.get(
                row.status, SessionPanel.STATUS["done"])
            pad = " " * self.INDENT
            room = self.WIDTH - len(pad) - 2
            body.append(f"{pad}{mark} {self._fit(row.name, room)}\n",
                        self._armed(styles.get(role, ""), row.thread_id))
        # Batch 55's reason -- a row this widget already sized must not be
        # re-wrapped by the Static underneath it, and a miscalculation
        # should clip visibly rather than reflow invisibly -- but the rule
        # is `text-wrap: nowrap` / `text-overflow: clip` on `#agent-panel`
        # now. `Content` carries neither flag and `from_rich_text` drops
        # both, so setting them on the Text stopped meaning anything the
        # moment the pin moved: silently, and on the widget least able to
        # afford a reflow. See `as_content`.
        self.display = True
        update_sized(self, body)

class SessionPanel(Static):
    """What is running in the background, and what just finished (§49,
    SS14 as amended in batch 258).

    RUNNING FIRST, THEN THE FIVE MOST RECENT FINISHED, marked. This was
    "live sessions only", and that was measured wrong in use: a session
    left the panel the moment it ended, and its end is also what wakes
    the agent, so the row vanished just as a new turn began. It read as
    the turn hiding it, and nobody could tell which sessions had finished
    without opening each one. The tool-call line still opens a session
    of any age; this is the glance, and five keeps it bounded in a
    session that starts many. The cap is app.py's, with the filter.

    A ROW SAYS HOW IT ENDED in the research panel's three marks (E14):
    `▸` running, `☑` exited 0, `☒` anything else -- a non-zero code,
    killed, timed out, or failed to start -- with the outcome after the
    command. The outcome is fitted FIRST and the command gives way to
    it, because the outcome is the half a finished row exists to show.

    PROCESS-WIDE, like AgentPanel above it and like ctrl+b's picker.
    SS11 scopes the five TOOLS to the caller's own thread, which is a
    rule about what the model may touch; what the person may SEE is a
    different question, and a panel that hid a subagent's sessions
    would disagree with the kill picker about what is running.

    Fed from core/shell_sessions.py's SessionActivity through app.py,
    never polled -- TodoPanel's split, and AgentPanel's: the sink says
    when, and this widget holds no authoritative copy of anything. It
    is handed ROWS ALREADY REDACTED AND ALREADY FITTED TO A LABEL, for
    SessionKillScreen's reason (batch 97): a command reaches a display
    surface only through check_output_policy, and keeping that call in
    app.py means this file never holds an unredacted one.

    Hidden until a session has started, GoalBanner-style -- the sidebar
    is twenty columns wide and its rows are contested.
    """

    #: AgentPanel's, measured the same way and for the same box.
    WIDTH = 18

    #: `status` -> (mark, style role). The research panel's pass marks
    #: and roles, so the sidebar's two progress lists read as one family.
    STATUS = {"running": (MARK_RUNNING, "tool"),
              "done": (MARK_DONE, "pass_done"),
              "failed": (MARK_FAILED, "error")}

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._rows: list = []
        # §108: the spinner frame, or None for the still mark.
        self._frame = None
        # TodoPanel's reason: a widget that renders nothing yet must not
        # be a visible empty box before its first update.
        self.display = False

    def running(self) -> bool:
        return any(row.get("status", "running") == "running"
                   for row in self._rows)

    def tick(self, frame) -> None:
        """The spinner moved (§108); redrawn only while a row is running."""
        self._frame = frame
        if self.running():
            self._redraw()

    def _styles(self) -> dict:
        try:
            app = self.app
        except Exception:  # noqa: BLE001 -- see Transcript._styles
            return {}
        return themes.styles_for(app)

    def show(self, rows) -> None:
        """Draw the sessions. `rows` is [{"id", "label", "status",
        "outcome"}], already redacted and in the order to draw: the
        running ones as they started, then the finished, newest first.
        `status` is a key of STATUS and defaults to running; `outcome` is
        empty while a session runs.

        An empty list hides the widget, which is how the panel closes
        without a second method meaning the same thing (ThreadCrumb's
        rule).
        """
        self._rows = list(rows)
        self._redraw()

    def restyle(self) -> None:
        """Re-render under the current theme (#183), like AgentPanel."""
        self._redraw()

    def on_click(self, event) -> None:
        """Open the session this row is about.

        A PLAIN CLICK, for AgentPanel's reason: a sidebar row is a
        control, and dragging across it selects nothing, so there is no
        text-selection gesture to dodge here the way the transcript's
        ctrl+click dodges one.
        """
        session_id = _clicked_meta(self, event, "session")
        if session_id:
            self.post_message(SessionSelected(session_id))

    def _redraw(self) -> None:
        if not self._rows:
            self.display = False
            self.update("")
            self._drawn_shape = None
            return

        styles = self._styles()
        body = Text()
        body.append("sessions\n\n")
        for row in self._rows:
            mark, role = self.STATUS.get(row.get("status", "running"),
                                         self.STATUS["running"])
            if row.get("status", "running") == "running":
                mark = running_mark(self._frame)
            outcome = row.get("outcome", "")
            room = self.WIDTH - 2
            if outcome:
                # The outcome is never cut: a row is the mark, a space,
                # and sixteen cells, and the command takes what is left.
                room -= cell_len(outcome) + 1
            label = AgentPanel._fit(row.get("label", ""), room)
            text = f"{label} {outcome}" if outcome else label
            body.append(
                f"{mark} {text}\n",
                meta_style(styles.get(role, ""), "session", row.get("id")))
        # AgentPanel's note: the nowrap/clip rule lives on the widget in
        # app.tcss, because `Content` carries neither flag.
        self.display = True
        update_sized(self, body)


class ThreadCrumb(Static):
    """Where you are, and every step back out (§47).

    `chat  \u203a  explore  \u203a  review`, each segment but the last armed
    with its own thread. The viewer needs a header row anyway to say
    what is being looked at, so making it the LINEAGE costs nothing and
    turns "up one level" into a visible click rather than hidden
    history. It is honest because the parent link is stored now: this
    is read from the database, not reconstructed from the order things
    were opened in.

    THE LAST SEGMENT IS NOT ARMED. It is where you already are, and a
    control that does nothing is worse than one that is plainly inert.

    Hidden when empty, GoalBanner-style, so the live conversation costs
    no row for a trail it does not need.
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._steps: list = []
        self.display = False

    def _styles(self) -> dict:
        try:
            app = self.app
        except Exception:  # noqa: BLE001 -- see Transcript._styles
            return {}
        return themes.styles_for(app)

    def show(self, steps) -> None:
        """Draw the trail. `steps` is [(label, thread_id)], root first.

        An empty list hides the widget, which is how the viewer closes
        its header without a second method meaning the same thing.
        """
        self._steps = list(steps)
        self._redraw()

    def restyle(self) -> None:
        """Re-render under the current theme (#183), like AgentPanel."""
        self._redraw()

    def on_click(self, event) -> None:
        thread_id = _clicked_thread(self, event)
        if thread_id:
            self.post_message(ThreadSelected(thread_id))

    def _redraw(self) -> None:
        if not self._steps:
            self.display = False
            self.update("")
            return

        styles = self._styles()
        body = Text()
        for index, (label, thread_id) in enumerate(self._steps):
            if index:
                body.append(CRUMB_SEPARATOR, styles.get("system", ""))
            here = index == len(self._steps) - 1
            if here:
                body.append(label, styles.get("assistant_label", ""))
            else:
                body.append(label, armed_style(styles.get("tool", ""),
                                               thread_id))
        body.append("    read-only \u2014 esc to go back",
                    styles.get("system", ""))
        # One line, elided rather than wrapped: a trail that reflowed
        # would take a second row from the transcript below it, and the
        # segment that matters most is the one you are standing on. The
        # rule is on `#thread-crumb` in app.tcss, for `as_content`'s
        # reason.
        self.display = True
        self.update(as_content(body))


class ResearchProgress(Static):
    """Live state of a /research run (ROADMAP_v2 §22).

    Fed by PipelineEvents, never polled -- the database checkpoints the
    pipeline writes are for durability, not for a UI to read back.

    The pass sequence is NOT a fixed ten-row checklist, because the
    pipeline's shape depends on its own findings: 3a/3b are skipped
    outright when no claim is factual, and 6a/6c repeat once per retry
    round. A pre-drawn list would show rows that never run and hide rows
    that run three times. So passes are appended as they start.

    Hidden until a run begins and left visible afterwards, so the last
    run's shape stays readable while its report is being read.
    """

    # Labels, not a slice of the tier name: the sidebar is 22 columns, and
    # truncating produced "unverifie 1" and would have made
    # UNVERIFIED_COVERAGE indistinguishable from UNVERIFIED.
    TIERS = (
        ("HIGH", "high"),
        ("MEDIUM", "medium"),
        ("LOW", "low"),
        ("UNVERIFIED", "unverified"),
        ("UNVERIFIED_COVERAGE", "uncovered"),
    )

    # §26. Code stages roughly double the row count, so the §22 window of 8
    # would push Pass 0 off before the run reached its own claims. Still a
    # WINDOW rather than the whole list: a Static does not scroll itself to
    # the bottom, so an unbounded list would leave the newest row out of
    # view -- the opposite of the problem being fixed.
    #
    # This used to say "#research-progress scrolls", and it never did
    # (batch 59). The panel carried `max-height` + `overflow-y: auto`,
    # which on a Static clips rather than scrolls -- EP3's trap, measured
    # here at one lost row. The SIDEBAR scrolls now; this window is what
    # keeps the newest row near the top of what it reveals.
    ROWS = 16

    #: ROADMAP_v3 §108 (PW3). A running row's figures, two columns in so
    #: they sit under the pass's name. MEASURED for the sidebar's 18 cells
    #: with its scrollbar up: the owner's `12k · 40k thought` is 19 with
    #: this indent at ordinary figures and more with large ones, so
    #: written and thought are a line each.
    DETAIL_INDENT = "  "
    WIDTH = 18

    def __init__(self, live=None, clock=None, **kwargs):
        super().__init__(**kwargs)
        self.display = False
        # §108. Where a running pass's live figures come from, and the clock
        # its elapsed time is read on; both injectable for the tests.
        self._live = live if live is not None else live_runs.runs.read
        self._clock = clock if clock is not None else time.monotonic
        self._frame = None
        self.reset()

    def reset(self) -> None:
        self._passes: list = []          # _PassRow, in the order they began
        self._tiers: dict = {}           # claim_id -> tier
        self._claims = 0
        self._retries = 0
        # ROADMAP_v3 §108 (PW5): the run's totals as the last `usage` event
        # carried them, when it arrived on this panel's clock, and whether
        # the run is still going -- its time counts on until it ends.
        self._usage = None
        self._usage_at = None
        self._live_run = False

    def start_run(self) -> None:
        self.reset()
        self._live_run = True
        self.display = True
        self._redraw()

    def usage(self, figures) -> None:
        """The run's totals, as stored after its latest pass (ROADMAP_v3
        §108, PW5), for the foot."""
        self._usage = figures if usage_view.readable(figures) else None
        self._usage_at = self._clock()
        self._redraw()

    def clear_for_thread(self) -> None:
        """Drop the run and hide, because the session changed threads.

        THE ONE-WAY REVEAL ABOVE IS DELIBERATE and stays (TodoPanel is the
        panel that hides again, for the reason its own tests record): a
        finished run's shape is worth reading while its report is on
        screen. That argument is about the thread the run belongs to, and
        it stops at the thread boundary.

        This panel was the last piece of per-thread state that survived a
        switch. `switch_to_thread` and `/new` already clear `_last_run`,
        `_live_claims` and the transcript on the stated rule that a stale
        panel pointing at the wrong thread is WRONG where a blank one is
        merely unhelpful -- and the research panel, which is the most
        panel-shaped thing in the sidebar, was missed at both sites. A
        failed run stayed on screen under a thread that never ran it, and
        so did a successful one; nothing distinguished them, because
        nothing cleared either.

        CLEARED rather than reloaded, and that is forced rather than
        chosen: a `PipelineRun` records its own pass threads and has no
        column naming the chat thread that launched it, so "this thread's
        run" is not a question the database can answer. Clearing is also
        what makes the sidebar agree with `/claims`, which already answers
        "No research run in this session yet" after a switch.
        """
        self.reset()
        self.display = False
        self._redraw()

    def pass_started(self, pass_id: str) -> None:
        self._passes.append(_PassRow(pass_id, started=self._clock()))
        self._redraw()

    def bind_thread(self, pass_id: str, thread_id) -> None:
        """The running pass `pass_id` writes `thread_id` (ROADMAP_v3 §108).

        Learned from the agent span the pass opens, which is bound the
        moment its thread exists -- before its first model call, when no
        pipeline event could carry it. The MOST RECENT row with this label,
        and only while it has no thread: passes with one label run one
        after another, and the snapshot that binds a pass is posted before
        its first call, so it reaches the app before the event that ends
        the pass. (Asking that the row also be unresolved, as
        `pass_completed` does, was a guard no ordering could reach; the
        mutation pass found it and it went.) A row keeps its thread once
        the pass ends, which is what makes a finished pass openable (PW4)."""
        for entry in reversed(self._passes):
            if entry.pass_id == pass_id:
                if entry.thread_id is None and thread_id is not None:
                    entry.thread_id = str(thread_id)
                    self._redraw()
                return

    def running(self) -> bool:
        """Whether any pass is running, so its figures need a clock."""
        return any(not entry.done for entry in self._passes)

    def run_ended(self) -> None:
        """The run is over (ROADMAP_v3 §108). A pass still unresolved is
        one the run failed or was abandoned in, and resolves as failed, as
        E14 resolves a skipped candidate: a row whose clock went on
        counting would describe a pass that is no longer running. A run
        that completed has none, and this changes nothing. The foot's time
        stops where the run's last stored figure left it (PW5)."""
        changed = self._live_run and self._usage is not None
        self._live_run = False
        for entry in self._passes:
            if not entry.done:
                entry.done = True
                entry.failed = True
                changed = True
        if changed:
            self._redraw()

    def tick(self, frame) -> None:
        """The sidebar's clock moved (§108): elapsed and waiting figures
        change with nothing else happening, and the spinner with them.
        A panel with nothing running is not redrawn."""
        self._frame = frame
        if self.running():
            self._redraw()

    def on_click(self, event) -> None:
        """Open the pass this row is about, running or finished (§108,
        PW4). A plain click, for AgentPanel's reason. A pass whose thread
        is not known yet, a code stage and the tallies are the same
        silence."""
        thread_id = _clicked_thread(self, event)
        if thread_id:
            self.post_message(ThreadSelected(thread_id))

    def pass_completed(self, pass_id: str, *, ok: bool) -> None:
        """`ok` is REQUIRED and keyword-only (#115/E14): a caller that
        cannot say whether the pass succeeded or died is exactly the
        caller this parameter exists to make think. With a default, an
        old call site would tick a FAILED row as done -- the one
        outcome worse than the stale row this batch fixes.

        Correlates to the most recent unresolved row with this label,
        the same scan pass_completed always used. Correct under ensemble
        mode's overlapping Pass 1 rows because candidates start and
        finish sequentially."""
        for entry in reversed(self._passes):
            if entry.pass_id == pass_id and not entry.done:
                entry.done = True
                entry.failed = not ok
                break
        self._redraw()

    def stage_completed(self, pass_id: str) -> None:
        """A zero-LLM stage (§26). Recorded as already done, because it
        was: it made no model call, so it has no observable running
        state."""
        self._passes.append(_PassRow(pass_id, done=True, is_stage=True))
        self._redraw()

    def restyle(self) -> None:
        """Re-render under the current theme (#183).

        Public wrapper over _redraw: the panel renders through Rich
        styles resolved per draw, so a /theme switch cannot reach it via
        tcss -- the same reason Transcript needs rerender()."""
        self._redraw()

    def tool_called(self, pass_id: str) -> None:
        """Counted here rather than carried on an event of its own -- see
        the note in core/reasoning/events.py about why there is no step
        kind. The count is what proves a quiet pass is working."""
        entry = self._current(pass_id)
        if entry is not None:
            entry.tools += 1
            self._redraw()

    def activity(self, pass_id: str, chars: int, thinking=None) -> None:
        """`pass_activity`'s totals: output and, since §108 (PW1), thinking,
        each its own figure."""
        entry = self._current(pass_id)
        if entry is not None:
            entry.chars = chars or 0
            entry.thinking = thinking or 0
            self._redraw()

    def _current(self, pass_id: str):
        for entry in reversed(self._passes):
            if entry.pass_id == pass_id and not entry.done:
                return entry
        return None

    def claim_extracted(self) -> None:
        self._claims += 1
        self._redraw()

    def claim_tiered(self, claim_id: str, tier) -> None:
        # Keyed by claim, not counted: a claim is re-tiered on every 6c
        # round, so counting would inflate the tally by one per round and
        # end up reporting more claims than the run has.
        self._tiers[claim_id] = tier
        self._redraw()

    def retried(self) -> None:
        self._retries += 1
        self._redraw()

    def _styles(self) -> dict:
        try:
            app = self.app
        except Exception:  # noqa: BLE001 -- see Transcript._styles
            return {}
        return themes.styles_for(app)

    def _redraw(self) -> None:
        styles = self._styles()
        body = Text()
        body.append("research\n\n")
        now = self._clock()
        for entry in self._passes[-self.ROWS:]:
            if entry.is_stage:
                marker, role = MARK_STAGE, "pass_done"
            elif entry.failed:
                # #115/E14. A row that ended badly must not share a
                # glyph with one that finished. This used to be the
                # transcript's own ✗; since batch 41 it is the ballot
                # box's failed form, which keeps E14's constraint and
                # puts the three pass outcomes in one visual family.
                marker, role = MARK_FAILED, "error"
            else:
                marker, role = (MARK_DONE, "pass_done") if entry.done \
                    else (running_mark(self._frame), "pass")
            # §108 (PW4). Armed with the pass's thread once it is known, so
            # a click opens the pass, running or finished. A stage has no
            # thread and stays unarmed.
            body.append(f"{marker} {pass_label(entry.pass_id)}\n",
                        armed_style(styles.get(role, ""), entry.thread_id))
            if not entry.done:
                for line in self._details(entry, now):
                    body.append(
                        f"{self.DETAIL_INDENT}"
                        f"{AgentPanel._fit(line, self.WIDTH - len(self.DETAIL_INDENT))}\n",
                        styles.get("tool", ""))
        if self._claims:
            body.append(f"\n{self._claims} claim(s)\n")
        for tier, label in self.TIERS:
            count = sum(1 for v in self._tiers.values() if v == tier)
            if count:
                body.append(f"  {label} {count}\n", styles.get(tier, ""))
        if self._retries:
            body.append(f"{self._retries} revision(s)\n")
        foot = self._foot(now)
        if foot:
            body.append("\n")
            for line in foot:
                body.append(f"{line}\n")
        update_sized(self, body)

    def _foot(self, now) -> list:
        """The run's totals (ROADMAP_v3 §108, PW5, the owner's layout):

            run 14m02s
            11 calls
            132k in · 9k out

        and, for a run on two models or more, each model's name and its
        own figures under it, since no figure adds two models (§97 UF7). A
        model's name alone unless two providers serve one name. Figures
        too wide for their indent take a line each rather than being cut.

        The calls and tokens are those of the passes that have ENDED: a
        running pass's own row says what it has spent so far. The time
        counts on from the last figure while the run is going."""
        if self._usage is None:
            return []
        calls, seconds, blocks = usage_view.run_totals(self._usage)
        if self._live_run and self._usage_at is not None:
            seconds += max(0.0, now - self._usage_at)
        lines = [f"run {live_runs.duration(seconds)}",
                 usage_view.calls_text(calls)]
        if len(blocks) == 1:
            return lines + self._token_lines(blocks[0][1], "")
        names = [model for (_provider, model), _tally in blocks]
        for (provider, model), tally in blocks:
            name = (model if model and names.count(model) == 1
                    else f"{provider} {model}".strip() or "model not named")
            lines.append(AgentPanel._fit(name, self.WIDTH))
            lines.extend(self._token_lines(tally, self.DETAIL_INDENT))
        return lines

    def _token_lines(self, tally, indent: str) -> list:
        parts = [f"{short_count(tally.totals[key])} {label}"
                 for key, label in (("input_tokens", "in"),
                                    ("output_tokens", "out"))
                 if tally.reported.get(key)]
        if not parts:
            return [f"{indent}tokens not reported"]
        line = " · ".join(parts)
        if len(indent) + cell_len(line) <= self.WIDTH:
            return [f"{indent}{line}"]
        return [f"{indent}{part}" for part in parts]

    def _details(self, entry, now) -> list:
        """A running pass's figures, a line each (ROADMAP_v3 §108, PW3):

            6m40s · 3 tools      how long it has run, and its tool calls
            waiting 1m05s        what it is doing, and for how long
            12k written          output streamed (`pass_activity`)
            40k thought          thinking streamed (PW1)
            41k in · 9k out      the provider's token counts so far

        The elapsed time and the figures come from this panel's events; the
        state line and the tokens from the pass's live record, the only
        place they exist while a call is out. A line with nothing to say is
        left out: no thread yet, no tokens until a call has returned."""
        lines = []
        head = [live_runs.duration(now - entry.started)]
        if entry.tools:
            head.append(f"{entry.tools} tool{'s' if entry.tools > 1 else ''}")
        lines.append(" · ".join(head))
        snap = None
        if entry.thread_id is not None:
            try:
                snap = self._live(entry.thread_id)
            except Exception:  # noqa: BLE001 -- a figure is not worth a crash
                snap = None
        if snap is not None and snap.live:
            state = _state_line(snap)
            if state:
                lines.append(state)
        if entry.chars:
            lines.append(f"{short_count(entry.chars)} written")
        if entry.thinking:
            lines.append(f"{short_count(entry.thinking)} thought")
        if snap is not None:
            tokens = []
            if snap.tokens_in is not None:
                tokens.append(f"{short_count(snap.tokens_in)} in")
            if snap.tokens_out is not None:
                tokens.append(f"{short_count(snap.tokens_out)} out")
            if tokens:
                lines.append(" · ".join(tokens))
        return lines


def _state_line(snap) -> str:
    """What a live run is doing, for a pass row (ROADMAP_v3 §108, PW3):
    `waiting 1m05s` while a call is out with no byte of it yet,
    `last byte 2s` while it streams, `fetch_url 12s` while a tool runs
    (`fetch_url +2 12s` for a group). Empty for a run that has ended."""
    took = live_runs.duration(snap.phase_for)
    if snap.phase == live_runs.WAITING:
        return f"waiting {took}"
    if snap.phase == live_runs.STREAMING:
        return f"last byte {took}"
    if snap.phase == live_runs.TOOLS and snap.tools:
        # The count is kept and the first name gives way, so a group of
        # three never reads as one tool.
        extra = len(snap.tools) - 1
        more = f" +{extra}" if extra else ""
        room = (ResearchProgress.WIDTH - len(ResearchProgress.DETAIL_INDENT)
                - len(took) - 1 - len(more))
        return f"{AgentPanel._fit(snap.tools[0], room)}{more} {took}"
    return ""


class _PassRow:
    """One row of the research panel. Mutable: the panel is its only
    writer, on the UI thread.

    It was a six-item list read by position until §108 gave it a thread,
    a start time and a thinking figure; nine positions would have been
    nine chances to read the wrong one."""

    __slots__ = ("pass_id", "done", "failed", "is_stage", "tools", "chars",
                 "thinking", "thread_id", "started")

    def __init__(self, pass_id, *, done=False, is_stage=False, started=0.0):
        self.pass_id = pass_id
        self.done = done
        self.failed = False
        self.is_stage = is_stage
        self.tools = 0
        self.chars = 0
        self.thinking = 0
        self.thread_id = None
        self.started = started


class SlashSuggest(Static):
    """The commands you could be typing, above the prompt (batch 55).

    Twenty-six slash commands were reachable only by remembering that
    `/help` exists -- the mount banner says so once and then scrolls away.
    This lists the ones whose name starts with what has been typed, and
    `tui/commands.py`'s `matching()` is what it lists, so the panel and
    `/help` read one registry and cannot drift.

    A widget in `#main`, NOT a screen. `#prompt` is `dock: bottom`, so a
    sibling yielded after the transcript lands directly above it -- the
    ThinkingIndicator/TodoPanel shape, hidden until it has something to
    say, `height: auto` so it costs nothing while hidden.

    Three things here are load-bearing.

    **It owns the selection, not the prompt.** How many entries fit is a
    function of the RENDERED WIDTH, and only the thing that draws knows
    that. Split the two and the prompt can highlight a sixth entry the
    panel had no room for -- an invisible selection that `enter` would
    then complete. `chosen` and `move()` are the whole interface.

    **The budget is on ROWS.** At most SUGGEST_MAX_ENTRIES entries and at
    most SUGGEST_MAX_ROWS rows, whichever binds first, stopping at the
    first entry that would overflow rather than skipping it -- a list that
    skipped would no longer be alphabetical and the order would read as
    arbitrary. At 80 columns most entries wrap to two rows, so the row cap
    is usually the one that bites: `/` shows four.

    **The window SLIDES** (batch 56). `_first` is where it starts and it is
    derived, never stored beside the selection: `move()` picks a command
    out of all the matches and `_budget()` scrolls the window the least
    it can to keep that command on screen. Batch 55 wrapped at the last
    DRAWN entry instead, which left twenty-two of twenty-six commands
    unreachable by keyboard under a panel whose own title said twenty-six.

    Because entries are one or two rows, a step down drops one entry from
    the top and gains one at the bottom -- or drops one and gains two. That
    is not a rule; it is the row budget refilling, and it is why the window
    changes SIZE as well as contents while it scrolls (measured: four
    entries over seven rows at the top of the list, four over eight one
    step later, five over seven in the middle). Two things follow, and
    neither is optional: `move()` refreshes with `layout=True`, and it is
    reached through app.py rather than called directly -- a panel that
    resizes takes rows from the transcript, and the scroll position that
    has to survive that is only knowable before the relayout.

    **A Static RE-WRAPS what you already wrapped.** The first draft wrapped
    each entry to `width - 2` and then drew continuation lines under a
    four-space gutter, so a two-line entry rendered as THREE rows, the
    height arithmetic was wrong by one per entry, and the ellipsis ended up
    on a row that had already been dropped. Both gutters have to fit inside
    the wrap width, and the outer Text carries `no_wrap` / `overflow="crop"`
    so that a miscalculation clips where it can be seen instead of
    reflowing where it cannot. The pin is a test that no rendered row is
    wider than the panel.

    A related trap in the same family: `Text.truncate()` on a WRAPPED line
    does nothing. The overflow is in the lines that were dropped, not in
    the line that was kept, so the line reads as complete when it is not --
    the ellipsis has to be appended deliberately.

    **The bottom border says which keys this spends** (batch 62). Four
    keys change meaning while the panel is open and none of them was
    written anywhere. Not the TITLE, which the count already holds --
    at 80 columns the label budget is 52 cells, the count is 25 and the
    hint is 42, so they cannot share the row. And not the FOOTER:
    `Screen.active_bindings` drops a binding only on `check_action`
    returning `is False`, and `tab`/`escape` must return `None` here so
    they still reach the focus system with the panel shut -- a shown
    binding would therefore sit in the footer greyed and permanent.

    The hint shortens by STATE first and by width second, and the state
    half is the title's own rule applied to a control: with one match
    `move()` wraps to the command it is already on, so `↑↓ move` would
    advertise a key that does nothing. Parts then drop from the LEFT
    while the rest overflows, rather than being truncated -- an
    ellipsised `esc dism…` is furniture, not help. What survives the
    narrowest terminal is therefore how to get rid of the panel, which
    is the useful key at a width where the entries are unreadable.

    The highlight is `reverse` rather than a palette role. TodoPanel's
    caution applies (only the theme-invariant roles are safe across all
    fourteen themes) and reverse is invariant by construction: it swaps
    whatever the theme already chose, so it adds no colour for
    tests/test_themes.py's contrast floors to fail to measure.
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        # EXPLICIT, TodoPanel's reason: nothing sets a list until the user
        # types a slash, which on many sessions is never, and a visible
        # empty box is worse than the thing it advertises.
        self.display = False
        self._matches: list = []
        # An index into _matches, NOT into the window: the window slides to
        # follow it (batch 56), and _first is where the window starts.
        self._selected = 0
        self._first = 0
        self._width = 0
        # Per entry, the rendered lines. Computed in get_content_height,
        # where the width arrives before the first paint.
        self._groups: list = []

    # -- what the prompt drives ---------------------------------------------

    def offer(self, matches: list, label: str | None = None) -> None:
        """Replace the list, hiding the panel when it is empty.

        `refresh(layout=True)`, not `update()`: the render is a function of
        the width, so the panel has to be re-MEASURED, not just repainted.
        """
        self._matches = list(matches)
        self._label = label
        self._selected = 0
        self._first = 0
        self._groups = []
        self.display = bool(self._matches)
        self.refresh(layout=True)

    def move(self, delta: int) -> None:
        """Move the highlight over ALL the matches, wrapping at the ends.

        Over the matches, not over what is on screen (batch 56). Wrapping
        at the last DRAWN entry left twenty-two of twenty-six commands
        unreachable by keyboard under a bare slash, on a panel whose own
        title said there were twenty-six.

        This sets the selection and nothing else. Where the window has to
        move so the selection is visible is `_budget`'s answer, because it
        is a function of the WIDTH -- which is the same split the class
        docstring already turns on.

        `layout=True` is load-bearing rather than tidy. A sliding window
        changes SIZE as well as contents (measured: four entries over seven
        rows at the top of the list, four over eight one step later, five
        over seven in the middle), and a plain `refresh()` leaves the
        widget measured at its old height with the extra row silently
        clipped.
        """
        self._ensure()
        if not self._matches:
            return
        self._selected = (self._selected + delta) % len(self._matches)
        self._groups = []
        self.refresh(layout=True)

    @property
    def chosen(self):
        """The highlighted command, or None when nothing is offered."""
        self._ensure()
        if not self.display or not self._matches:
            return None
        return self._matches[min(self._selected, len(self._matches) - 1)]

    @property
    def visible(self) -> list:
        """The commands actually on screen, in order.

        The honest accessor, and it exists because the obvious spelling --
        `_matches[:shown]` -- quietly assumes a window that starts at zero,
        which stopped being true the moment the list could scroll.
        """
        self._ensure()
        return self._matches[self._first:self._first + len(self._groups)]

    @property
    def shown(self) -> int:
        """How many entries the last measurement had room for."""
        self._ensure()
        return len(self._groups)

    def _ensure(self) -> None:
        """Measure now if a layout pass has not happened yet.

        `offer()` and `move()` clear the groups and the next layout
        recomputes them, but a key pressed in between -- or a test that
        offers and asks in one breath -- would otherwise see an empty list
        and no selection.
        """
        if not self._groups and self._matches and self._width:
            self._budget(self._width)

    # -- measuring -----------------------------------------------------------

    def _entry(self, command, inner: int) -> list:
        """One command's rendered lines, at most SUGGEST_MAX_LINES of them.

        `/name SEP summary  usage`, in that order: the reverse order pushes
        the DESCRIPTION off the entry for the two commands whose flags are
        long, and the description is the half this panel exists for. The
        flags are what truncates.
        """
        body = getattr(command, "prefix", "/") + command.name + SUGGEST_SEP + command.summary
        if command.usage:
            body += "  " + command.usage
        lines = list(Text(body).wrap(Console(width=inner), inner, no_wrap=False))
        if len(lines) > SUGGEST_MAX_LINES:
            lines = lines[:SUGGEST_MAX_LINES]
            # crop THEN append: truncate(overflow="ellipsis") is a no-op
            # here, because this line is not the one that overflowed.
            lines[-1].truncate(max(0, inner - 1), overflow="crop")
            lines[-1].append(SUGGEST_ELLIPSIS)
        return lines

    def _fill(self, first: int, inner: int) -> list:
        """The entries that fit starting at `first`, under both caps."""
        groups, used = [], 0
        for command in self._matches[first:first + SUGGEST_MAX_ENTRIES]:
            lines = self._entry(command, inner)
            if used + len(lines) > SUGGEST_MAX_ROWS:
                break
            groups.append(lines)
            used += len(lines)
        return groups

    def _budget(self, width: int) -> None:
        """Where the window sits, what fits in it, and the title.

        The window is DERIVED from the selection rather than stored beside
        it, so the two cannot disagree: `move()` says which command is
        chosen and this says which commands can be seen.

        Scrolling is minimal in both directions -- the window advances only
        far enough to keep the selection visible, and jumps straight to it
        going the other way. Because the entries are one or two rows, that
        is what makes a step down drop one entry and gain one, or drop one
        and gain TWO: it is the row budget refilling, not a rule of its own.

        The loop terminates because `first` only rises and a single entry
        is at most SUGGEST_MAX_LINES rows, so `first == self._selected`
        always yields a window containing the selection. The empty guard is
        what keeps that true -- with no matches `_fill` returns nothing and
        the condition could never be met.

        No minimum width: a terminal too narrow to read is still bounded
        here, because the two-line cap holds whatever the wrap does, so the
        panel degrades to something short rather than to something
        unbounded. MIN_WRAP_WIDTH's posture, one line up the same street.
        """
        self._width = width
        if not self._matches:
            self._groups = []
            self._first = 0
            return
        inner = max(1, width - len(SUGGEST_CONT))
        if self._selected >= len(self._matches):
            self._selected = 0
        first = min(self._first, self._selected)
        while True:
            groups = self._fill(first, inner)
            if self._selected < first + len(groups):
                break
            first += 1
        self._first = first
        self._groups = groups
        # #30/M14: a capped list that does not say it is capped reads as
        # "this is everything". Shown-of-MATCHED rather than shown-of-all,
        # because "4 of 26" under a typed `/c` would claim twenty-two
        # candidates that do not exist. Both numbers are counted, never
        # written down -- register a twenty-seventh command and the bare
        # `/` title says 27 with no edit here.
        #
        # The RANGE appears only once the list can scroll (batch 56). On a
        # list that fits entirely there is nowhere to be, so "1-1 of 1"
        # would be noise where "1 of 1" is a fact.
        if len(groups) == len(self._matches):
            span = str(len(groups))
        else:
            span = f"{first + 1}-{first + len(groups)}"
        title = f"{span} of {len(self._matches)} · {getattr(self, '_label', None) or '/help for all'}"
        if self.border_title != title:
            self.border_title = title
        # Batch 62. The same honesty rule one row down, applied to a
        # control instead of to a count: `↑↓ move` is a claim about a
        # key, and with one match that key does nothing.
        #
        # `width - 2` is the border label's budget, MEASURED rather than
        # reasoned: textual truncates a label at the outer width minus
        # six, and `border: solid` plus `padding: 0 1` makes the outer
        # width four more than the one handed here. Change either in
        # app.tcss and this constant is wrong -- which is why the pilot
        # test asserts the drawn row carries no ellipsis.
        #
        # cell_len, not len: the arrows are East-Asian AMBIGUOUS width,
        # exactly like the SUGGEST_SEP this panel already ships.
        parts = list(SUGGEST_HINT_REST)
        if len(self._matches) > 1:
            parts.insert(0, SUGGEST_HINT_MOVE)
        while parts and Text(
                SUGGEST_HINT_SEP.join(parts)).cell_len > width - 2:
            parts.pop(0)
        hint = SUGGEST_HINT_SEP.join(parts) or None
        # Guarded for the title's reason, and it is not tidiness:
        # `_BorderTitle.__set__` calls `refresh()` and this runs from
        # `render()`, so an unguarded assignment schedules a paint from
        # inside a paint. It converges because the second pass compares
        # equal -- `border_subtitle` hands back markup, and neither
        # string carries any.
        if self.border_subtitle != hint:
            self.border_subtitle = hint

    def get_content_height(self, container, viewport, width: int) -> int:
        # Textual hands the width here BEFORE the first paint, which is the
        # only place it is knowable while the panel is still hidden.
        self._budget(width)
        return sum(len(group) for group in self._groups)

    # -- drawing -------------------------------------------------------------

    def render(self):
        width = self.size.width or self._width
        if width and (width != self._width or not self._groups):
            self._budget(width)
        rows = []
        for index, group in enumerate(self._groups):
            for offset, line in enumerate(group):
                gutter = SUGGEST_LEAD if offset == 0 else SUGGEST_CONT
                row = Text(gutter, no_wrap=True, overflow="crop")
                row.append_text(line)
                # Padded to the full width so the highlight is a BAR rather
                # than a stripe the length of the text.
                row.pad_right(max(0, width - row.cell_len))
                if index == self._selected - self._first:
                    row.stylize(SUGGEST_HIGHLIGHT)
                rows.append(row)
        body = Text(no_wrap=True, overflow="crop")
        for position, row in enumerate(rows):
            if position:
                body.append("\n")
            body.append_text(row)
        return body


class PromptInput(TextArea):
    """The box the user types into. Wraps, grows to four rows, and since
    batch 55 offers the slash commands while one is being typed.

    It was a plain `Input` until batch 54, and an `Input` is single-line by
    construction -- `height: 3` in its own DEFAULT_CSS, one text row, no
    wrap, horizontal scroll. A prompt longer than the box showed its last
    ~70 columns and nothing before them, so a paragraph could not be read
    back before it was sent. `TextArea` is the only multi-line widget in
    the pinned textual, so this is a swap rather than a setting.

    The GROWING is `soft_wrap` plus `height: auto` in app.tcss, and those
    two are the feature: a long line wraps and the box gets taller on its
    own, with no key pressed. `ctrl+j` is for a break the user WANTS.

    Four things here are load-bearing.

    `value`. `TextArea` calls it `text`, and roughly sixty test sites plus
    the app's own submit handler say `.value`. An alias is a one-line
    adapter; renaming them would have been sixty edits across five files
    to make a rendering change, and every one of those files is about
    something else. It is a property over `text`, not a second store --
    two writers of one string is the shape §22 spent a section removing.

    `priority=True` on enter. `TextArea._on_key` maps enter to a newline
    insert and calls `event.stop()` / `event.prevent_default()`, which
    beats an ordinary binding: measured on the installed textual (D22,
    both ways -- without the flag enter inserts and never submits). It
    reads like caution and is the opposite. Re-read on 8.2.8 when the
    pin moved: `_on_key` still maps enter through `insert_values` and
    still stops the event, so the flag is still what makes this a
    prompt box rather than a text editor.

    `ctrl+j` is what carries the newline; `shift+enter` is a courtesy.
    Every half of that courtesy the CODE owns works now, and it is still
    not the key. Textual turned the kitty keyboard protocol on in its
    LINUX drivers alone through 6.5, which is why batch 54 called this
    binding unreachable here; 6.6.0 added it to
    `drivers/windows_driver.py`, which writes `ESC [>1u` when application
    mode starts, and the parser turns `ESC [13;2u` into `shift+enter`.
    Both measured on 8.2.8 and both pinned by
    `TestShiftEnterIsStillNotTheKey`, because that is the sentence that
    went stale unnoticed for twenty months last time.

    What is left is the TERMINAL. This driver reads console records and
    keeps the translated character alone, discarding the modifier state,
    so that escape sequence is the only route a modified Enter has -- and
    a terminal that does not implement the protocol still sends a bare CR,
    which reads as `enter` and submits the half-written message. Windows
    Terminal shipped support in Preview 1.25 and this is developed on
    1.24, so the press has never been observed here and the courtesy stays
    unclaimed. `ctrl+j` is byte 0x0a, parses to its own
    key, is bound by neither Input, TextArea, App nor Footer, and is
    exactly what iTerm2 / VS Code / Windows Terminal emit once configured
    to send a newline on shift+enter. `alt+enter` is the obvious third
    guess and is a dead end: fed `ESC CR` the parser yields no key at all,
    and a second one behind it degrades to `escape`, `enter`.

    **`load_text` is where typing is told apart from assignment** (batch
    55), and it is the seam the whole suggestion panel hangs off. Setting
    `.value` posts `TextArea.Changed` exactly as a keystroke does --
    measured -- so a panel driven straight off that message would open in
    the ~73 `query_one("#prompt").value = "/..."` sites across four test
    files and turn each one's single `press("enter")` into a COMPLETION
    instead of a dispatch. The line to draw is not a test accommodation:
    assignment is the API, typing is the user, and textual draws the same
    line itself -- `_replace_via_keyboard`'s docstring says "as opposed to
    the API". That method covers inserts only (backspace does not go
    through it, measured), and this panel must react to deletions, so the
    seam is `load_text` instead: the single public funnel behind both
    `.text =` and `.value =`.

    `tab_behavior` stays at its "focus" default, deliberately. Under
    "indent" `TextArea._on_key` also swallows `escape` (it focuses the
    next widget), and tab/escape behaving as they did under `Input` is
    worth more here than tab-indenting a chat message. Batch 55 spends
    both keys, but only while the panel is open: `check_action` hands them
    back to the focus system and to nobody the rest of the time.

    The placeholder is the border TITLE. `TextArea` has a native
    `placeholder` reactive that renders inside the box when it is empty,
    so assigning the same string to both drew it twice -- once on the
    frame, once in the text. Taking it as a `placeholder=` keyword anyway
    keeps the call site in app.py reading as it always did; it is simply
    never assigned to `self.placeholder`.
    """

    BINDINGS = [
        Binding("enter", "submit", "Submit", show=False, priority=True),
        Binding("ctrl+j", "newline", "Newline", show=False),
        Binding("shift+enter", "newline", "Newline", show=False),
        # Both gated by check_action, so with no panel open they are the
        # keys they have always been: tab moves focus, escape reaches
        # whoever wants it.
        Binding("tab", "complete", "Complete", show=False),
        Binding("escape", "dismiss_suggestions", "Dismiss", show=False),
        # ROADMAP_v3 §59 (UI2, UI8). The next agent in config.yaml's
        # `agent_cycle`, and ONLY here in the prompt. Textual's Screen binds
        # shift+tab to reverse focus, and a plain app binding loses to it;
        # binding it on the focused prompt instead leaves reverse focus
        # working from everywhere else and never reaches a modal, whose
        # buttons are focused, not the prompt. Gated like tab: with no
        # roster it declines, and reverse focus gets the key.
        Binding("shift+tab", "cycle_agent", "Next agent", show=False),
    ]

    # CLASS attributes, not set in __init__: `load_text` runs during
    # TextArea.__init__, before any assignment of ours could have happened.
    suggest = None          # the SlashSuggest panel; app.py hands it over
    _api_edit = False       # the next Changed came from .value, not a key
    _dismissed = False      # escape latched the panel shut
    _completing = False     # ...and that .value came from tab or enter
    file_completion = None  # app supplies a cached, I/O-free callback
    _suggest_enabled = False

    class Submitted(Message):
        """Posted when enter is pressed. `Input.Submitted`'s shape.

        A distinct message type rather than reusing `Input.Submitted`, and
        that is a fix as much as a necessity: `Input.Submitted` BUBBLES
        past a modal's own handler to the app's (measured -- the screen
        handler runs and then the app's), so enter in ReviewScreen's note
        box reached the prompt's submit handler, which cleared the note
        and dispatched it as a slash command if it began with one.
        """

        def __init__(self, prompt: "PromptInput", value: str) -> None:
            self.prompt = prompt
            self.value = value
            super().__init__()

        @property
        def control(self) -> "PromptInput":
            return self.prompt

    class SuggestionsChanged(Message):
        """The command list to offer, after a keystroke (batch 55).

        A message rather than the prompt writing to the panel directly, so
        app.py stays the one place that touches both this and the
        transcript -- which it has to, because a panel opening SHRINKS the
        transcript and textual does not re-pin a scroll on shrink.
        """

        def __init__(self, prompt: "PromptInput", matches: list,
                     label: str | None = None) -> None:
            self.prompt = prompt
            self.matches = matches
            self.label = label
            super().__init__()

        @property
        def control(self) -> "PromptInput":
            return self.prompt

    class SuggestionsMoved(Message):
        """The arrow keys, asking the panel to move its highlight.

        A message rather than a direct `suggest.move()` call, and batch 56
        is what made that necessary: the window SLIDES now, so a move can
        change the panel's HEIGHT, and a panel that changes height takes
        rows from the transcript. Whether the reader was at the bottom is
        knowable only before that relayout, so the move has to happen
        inside app.py's pin -- the same one `SuggestionsChanged` uses.
        """

        def __init__(self, prompt: "PromptInput", delta: int) -> None:
            self.prompt = prompt
            self.delta = delta
            super().__init__()

        @property
        def control(self) -> "PromptInput":
            return self.prompt

    def __init__(self, placeholder: str = "", **kwargs) -> None:
        super().__init__(soft_wrap=True, show_line_numbers=False, **kwargs)
        # Never assigned to self.placeholder: TextArea renders that reactive
        # inside the box when empty, which drew the hint twice (frame and
        # text). The border title is the only placeholder this box has.
        self.border_title = placeholder

    @property
    def value(self) -> str:
        return self.text

    @value.setter
    def value(self, new_value: str) -> None:
        self.text = new_value

    # -- the suggestion panel -----------------------------------------------

    def load_text(self, text: str) -> None:
        # See the docstring: this is the API half of the API/keyboard
        # split, and `.value =` reaches it through `.text =`.
        self._api_edit = True
        self._suggest_enabled = False
        super().load_text(text)

    def _mention_cursor_offset(self) -> int:
        row, column = self.cursor_location
        return sum(len(line) + 1 for line in self.text.split("\n")[:row]) + column

    def _location(self, offset: int) -> tuple[int, int]:
        before = self.text[:offset]
        return before.count("\n"), len(before.rsplit("\n", 1)[-1])

    def refresh_suggestions(self) -> None:
        """Re-filter cached rows after typing, cursor movement or indexing."""
        label = None
        context = (self.file_completion(self.text, self._mention_cursor_offset())
                   if self.file_completion else None)
        if context is not None:
            _, matches, label = context
        else:
            matches = commands.matching(self.text)
        if not matches:
            self._dismissed = False
        self.post_message(self.SuggestionsChanged(
            self, [] if self._dismissed else matches, label))

    def on_text_area_selection_changed(self, event: TextArea.SelectionChanged) -> None:
        if self._suggest_enabled and not self._api_edit:
            self.refresh_suggestions()

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        if self._api_edit:
            # Assignment is not typing. It also CLOSES the panel, which is
            # what makes `event.prompt.value = ""` on submit tidy up.
            self._api_edit = False
            self._dismissed = False
            if self._completing:
                # ...except the one assignment a keystroke made. See
                # `_complete`.
                self._completing = False
                self._suggest_enabled = True
                self.refresh_suggestions()
                return
            self.post_message(self.SuggestionsChanged(self, []))
            return
        self._suggest_enabled = True
        self.refresh_suggestions()

    def _panel_open(self) -> bool:
        return self.suggest is not None and self.suggest.display

    def _complete(self) -> bool:
        """Put the highlighted command in the box. True if one was taken."""
        if not self._panel_open():
            return False
        command = self.suggest.chosen
        if command is None:
            return False
        if getattr(command, "prefix", "/") == "@":
            context = self.file_completion(self.text, self._mention_cursor_offset())
            if context is None:
                return False
            mention, _, _ = context
            replacement = "@" + command.name
            # Reuse an existing separating space without losing the suffix.
            reuse = self.text[mention.end:mention.end + 1] == " "
            self.replace(replacement + ("" if reuse else " "),
                         self._location(mention.start), self._location(mention.end),
                         maintain_selection_offset=False)
            self.move_cursor(self._location(mention.start + len(replacement) + 1))
            return True
        # The TRAILING SPACE is doing two jobs: for a command with no
        # argument completer `matching()` is empty once the line has a
        # space in it, so the panel closes on its own, and deleting that
        # one character is what brings it back.
        self.value = "/" + command.name + " "
        # load_text leaves the cursor at the START of the document, which
        # would have the next typed argument land in front of the command.
        self.move_cursor(self.document.end)
        # RE-OFFER (batch 84), through a FLAG rather than a message posted
        # from here. The assignment above went through `load_text`, which
        # queues a `TextArea.Changed` -- so anything posted here is handled
        # BEFORE that Changed arrives and is then overwritten by the empty
        # list its api-edit branch posts. Measured: the panel came back
        # with 133 rows and was cleared a tick later.
        #
        # The branch exists because assignment is the API and typing is the
        # user; a tab is the user, which is why this one re-offers. For
        # every command without an argument completer it posts the same
        # empty list that branch already did.
        self._completing = True
        return True

    def check_action(self, action: str, parameters) -> bool | None:
        # None, not False: False would DISABLE the key, where None declines
        # it and lets the press carry on to the focus system (tab) or to
        # nobody (escape) -- which is what both did before batch 55.
        if action in ("complete", "dismiss_suggestions"):
            return True if self._panel_open() else None
        if action == "cycle_agent":
            # None for the same reason: decline, so the press reaches the
            # Screen's focus_previous. getattr because the prompt is also
            # mounted in harness apps that have no agents at all.
            available = getattr(self.app, "can_cycle_agent", None)
            return True if available is not None and available() else None
        return True

    # -- actions -------------------------------------------------------------

    def action_submit(self) -> None:
        # Enter ALWAYS completes while the panel is open, so a fully typed
        # /help takes two presses. The alternative -- submit when the typed
        # token already equals the highlighted name -- is a coin flip from
        # the user's side and stops being well defined the day two commands
        # share a prefix.
        if self._complete():
            return
        self.post_message(self.Submitted(self, self.text))

    def action_newline(self) -> None:
        self.insert("\n")

    def action_complete(self) -> None:
        self._complete()

    def action_dismiss_suggestions(self) -> None:
        self._dismissed = True
        self.post_message(self.SuggestionsChanged(self, []))

    def action_cycle_agent(self) -> None:
        self.app.cycle_agent()

    def action_cursor_up(self, select: bool = False) -> None:
        # `select` is shift+up, which is a text selection and stays one.
        # Everything else: batch 54 made this box multi-line, so the arrow
        # keys have to go back to moving the CURSOR the moment the panel
        # is closed.
        if not select and self._panel_open():
            self.post_message(self.SuggestionsMoved(self, -1))
            return
        super().action_cursor_up(select)

    def action_cursor_down(self, select: bool = False) -> None:
        if not select and self._panel_open():
            self.post_message(self.SuggestionsMoved(self, 1))
            return
        super().action_cursor_down(select)


def new_lines_marker(count: int) -> str:
    """A transcript's bottom-border note while its reader is scrolled up
    (ROADMAP_v3 §103 SV1): empty until output arrives below them, then how
    many rows of it. The owner chose a count over a standing "more below",
    which the scrollbar already says."""
    if count <= 0:
        return ""
    return f"\u25bc {count} new line{'' if count == 1 else 's'} below"


def _highlight_span(strip: Strip, start: int, end: int, style: Style) -> Strip:
    """`strip` with characters `[start, end)` drawn in `style` (§103 SV2).

    CHARACTERS, not cells, and that is the one thing here that is easy to
    get wrong. The positions the screen hands back count characters --
    `Strip.apply_offsets` advances by `len(segment.text)`, and the
    compositor walks a wide character's two cells back to one index -- so
    a cell split such as `Segment.divide` would highlight a row of CJK text
    at the wrong place. `end == -1` is "to the end of the row", which is
    `Selection.get_span`'s convention.
    """
    out = []
    position = 0
    for segment in strip:
        text, base, control = segment
        first, past = position, position + len(text)
        position = past
        if control or past <= start or (end != -1 and first >= end):
            out.append(segment)
            continue
        cut = max(start - first, 0)
        stop = len(text) if end == -1 else min(end - first, len(text))
        if cut:
            out.append(Segment(text[:cut], base))
        out.append(Segment(text[cut:stop], base + style if base else style))
        if stop < len(text):
            out.append(Segment(text[stop:], base))
    return Strip(out, strip.cell_length)


class Transcript(RichLog):
    """The conversation. Code fences render highlighted via Rich's Syntax.

    Token deltas are buffered and committed AT LINE BOUNDARIES THIS WIDGET
    COMPUTES (§38 O7), so an answer appears as it is written. RichLog
    appends and cannot rewrite a row it has already drawn, so a delta
    cannot simply be painted: a chunk is only committable once it ends
    where a rendered row ends.

    Two rules decide that, in order:

      - everything up to and including the last newline is committable;
      - past that, a tail longer than one rendered row is committed up to
        its last space. That second rule is what makes a single long
        paragraph stream rather than arriving whole at the end of the
        turn, and it is why the wrap has to be ours: Rich would soft-wrap
        the row we are still appending to.

    A chunk is held back while a ``` fence is open, and the check is
    against `_stream_text + chunk` rather than the whole pending buffer --
    a block whose closing fence has no newline after it yet puts the last
    newline INSIDE the fence, so an otherwise-committable prefix would
    render an unterminated opener as plain text and leave _split_fences
    counting from the wrong place for the rest of the answer. Holding is
    what keeps §26's syntax highlighting working: a fence rendered plain
    now cannot be restyled when it closes.

    This USED to buffer everything until flush_stream(), and the docstring
    here said so: "a plain answer with no tool calls shows nothing until
    the turn ends... this is not progressive rendering, and anyone chasing
    streaming latency should look here first." They should still look
    here first; the answer is now the two rules above.

    A TERMINAL RESIZE RE-LAYS THE TRANSCRIPT since batch 112, which is
    what this paragraph used to say was a known edge. RichLog renders at
    write time and stores Strips, so nothing re-wraps itself and every row
    drawn before a drag kept the width it was drawn at -- not only an
    answer in flight. `_entries` keeps the unwrapped source, so a replay
    puts it right; what took nine batches is that `rerender()` opens with
    `flush_stream()`, which ENDS an open answer span, so routing a resize
    to it would split a live answer into two entries under two
    `venastine ›` labels. `reflow()` is the replay that leaves the span
    open -- see `_uncommit_partial_line` for the one thing it has to move
    first -- and `on_resize` coalesces it. A pane the switcher HIDES is a
    different cause with the same look, fixed earlier: see `_region_width`.

    §26 adds two things and one obligation.

    COLOUR, by role rather than by call site. tui/themes.role_styles()
    resolves them against the active theme; see the note there about why a
    RichLog cannot use app.tcss's variables.

    AN ENTRY LOG. `_entries` keeps (role, raw_text) for everything written,
    and it earns its place twice: RichLog cannot restyle what it has
    already rendered, so a /theme switch mid-session needs rerender() to
    replay; and /copy needs the session's text, which RichLog stores only
    as rendered segments. One list rather than two mechanisms.

    The obligation: every write path must go through _emit(), or a line
    lands on screen and is absent from both the replay and the copy. That
    is the same "two writers of related data" shape §22 spent a section
    removing from the trace. §38 keeps it by a different route for a
    streamed span: the rows go out in pieces, but `_entries` holds ONE
    entry per span, updated in place. Appending per chunk would split a
    copied answer across as_text()'s "\\n\\n" joins and make rerender()
    draw a "venastine ›" label per fragment.

    §43 moves that label. It belongs to the TURN, not to an answer span:
    one "venastine ›" above the model's first output of the turn,
    whether that output is reasoning, text or a tool call, retired by
    the next "you ›". See _open_label for why, and note the property
    that makes it safe -- placement is a pure function of the role
    sequence in `_entries`, so rerender() reproduces it rather than
    approximating it. A re-render that moves a label is the same defect
    as one that reflows a paragraph.
    """

    def __init__(self, **kwargs):
        # ROADMAP_v3 §103. `auto_scroll` OFF FOR GOOD: RichLog scrolls to
        # the end on every write whatever the reader is doing, which is the
        # defect -- measured, a reader at row 5 of 40 was at the bottom
        # again after five streamed rows. `write()` passes
        # `scroll_end=False` and the follow flag below decides instead.
        super().__init__(wrap=True, markup=False, auto_scroll=False, **kwargs)
        self._pending = ""
        self._entries: list[tuple[str, str]] = []
        # Batch 65. Click TARGETS for entry N, when the drawn line is
        # too short to be one -- see `markdown.link_spans`. A side
        # table rather than a third element in the tuple above, because
        # `_entries` is read by /copy, by last_answer() and by the
        # replay contract, and a link is a rendering fact about a line
        # rather than part of what was said. Keyed by INDEX, which
        # rerender() already walks.
        self._links: dict[int, tuple] = {}
        # §47, widened by §49 (SS14). entry index -> (kind, call id) for
        # the call that drew that line, where kind says whether clicking
        # it opens a thread or a session.
        self._opens: dict = {}
        # §38. An assistant span with rows already on screen: its label is
        # drawn and its single entry is open at _entries[-1].
        self._stream_open = False
        self._stream_text = ""
        # The same pair for a thinking span, tracked separately because
        # the two interleave -- thinking, text, a tool call, thinking
        # again -- and opening either closes the other.
        self._thinking_pending = ""
        self._thinking_open = False
        self._thinking_text = ""
        # §43 (RM1). Whether this turn's `venastine ›` has been drawn.
        # ONE label per turn, above the model's first output of it
        # whether that output is reasoning or text -- see _open_label.
        self._label_in_force = False
        # Batch 112 (TECHNICAL_DEBT 23). The width the rows on screen were
        # laid out at -- maintained in `write()`, which every draw path
        # funnels through -- and the pending coalesced redraw. None before
        # the first write, which no real width equals, so the first resize
        # always reflows rather than having to guess what was drawn.
        self._drawn_width: int | None = None
        self._reflow_timer = None
        # Batch 113 (TECHNICAL_DEBT 25). How many entries were on screen
        # when the span now streaming began, which is where
        # `retract_to_mark` truncates back to. None means nothing is
        # retractable. See that method for why a mark and not a span.
        self._retract_mark: int | None = None
        # ROADMAP_v3 §103 (SV1). Whether new output scrolls this pane, how
        # many rows have arrived below a reader who scrolled up, whether a
        # redraw is emptying and refilling the pane (so the rows it draws
        # again are not new, and a reset inside it is a repaint rather than
        # a new pane), and whether a scroll to the end is already queued.
        # See `following` for the rule.
        self._following = True
        self._unseen = 0
        self._redrawing = 0
        self._end_pending = False
        # Batch 145. Three, and each one is measured -- see
        # `_strip` for the vocabulary and `_new_strippers` for why the
        # count is three rather than one.
        self._new_strippers()

    def _new_strippers(self) -> None:
        """One stripper per independent ingress stream (batch 145).

        THREE, not one, and not one per call:

        `_entry` takes complete strings -- every `write_*` path -- so it is
        fed and flushed within the call and carries nothing between two
        unrelated entries.

        `_answer` and `_thinking` are held ACROSS deltas, because a
        sequence split over two of them is ordinary rather than a corner:
        the model's chunk boundaries fall wherever the provider put them,
        which is the same argument `core/ansi.py` makes about a pipe. A
        fresh stripper per delta was measured both ways and both are wrong
        -- dropping the carry turns `hi ESC [` + `2Jthere` into
        `hi 2Jthere`, and flushing it per call emits the ESC itself.

        They are SEPARATE from each other for the reason `_thinking_pending`
        is separate from `_pending` one screen up: the two spans interleave,
        and a shared stripper carries one span's unterminated sequence into
        the other. Measured -- an open CSI from the answer ate the `t` of
        the next reasoning chunk, because 0x74 is inside the CSI final-byte
        range, so the sequence terminated on the reasoning text's first
        character.

        `release_unterminated=False` on all three. The pty's default is to
        release a carry that never completed as text; here the text is
        handed to a terminal, where `ESC [` with no final byte consumes
        whatever is drawn next, so an unterminated sequence is dropped.
        `core/ansi.py` argues both contracts where the flag is defined.
        """
        self._entry_ansi = AnsiStripper(release_unterminated=False)
        self._answer_ansi = AnsiStripper(release_unterminated=False)
        self._thinking_ansi = AnsiStripper(release_unterminated=False)

    def _strip(self, stripper, text: str) -> str:
        """The ONE redaction of terminal control sequences this widget does.

        A function rather than three call sites spelling it out, for the
        reason batch 144 spent a surface on: five sinks each composing
        their own version of one transform is how two of them end up with
        different vocabularies, and nothing can tell you which.

        Returns the text with every escape sequence removed, in BOTH
        encodings (`ESC [` and U+009B alike, batch 145's addition to
        `core/ansi.py`). What it does NOT do is announce anything: this
        widget does no logging, deliberately -- `on_log_record_message`
        feeds routed records straight back into `write_role`, and a
        Transcript that logged while writing would close that loop. The
        count is kept instead and `tui/app.py` reads it, which is the
        layer that knows whose text this was.
        """
        return stripper.feed(text)

    def take_stripped_count(self) -> int:
        """How many control sequences have been removed since the last ask.

        READ-AND-CLEAR, so the caller gets a count per turn rather than a
        total that only grows -- `tui/app.py` asks once when a turn ends.
        """
        total = 0
        for stripper in (self._entry_ansi, self._answer_ansi,
                         self._thinking_ansi):
            total += stripper.sequences_removed
            stripper.sequences_removed = 0
        return total

    def write(self, content, *args, width=None, **kwargs):
        """Write at the width this pane will be SHOWN at (§47).

        `RichLog.write` wraps at WRITE time -- 8.x stores Strips --
        measuring the widget's own region, which is 0 while the switcher
        hides this pane and is then floored to min_width (78). Both panes
        are written hidden (see `_region_width`), so a `width=None` write
        there is handed the width RichLog would have chosen with the pane
        on screen; our own pre-wrap (thinking, lists, diffs, streamed
        commits) reads the same region through `_wrap_width`, so the two
        halves of one transcript cannot break at two widths.

        The borrowed REGION is not that width, and passing it is the
        obvious shortcut this used to take. An explicit width switches off
        RichLog's shrink, so a renderable that pads to its render width --
        a code block under a syntax theme with a background -- drew edge
        to edge where the same block on screen stopped at
        max(longest line, 78). Both shipped syntax themes are transparent,
        which is why nobody saw it; the width pins run under monokai.

        An explicit width is the caller's and passes through untouched.

        `*args` because Textual itself replays deferred writes
        positionally (`self.write(*deferred_render)` on resize, with
        content/width/expand/shrink/scroll_end all filled) -- a
        keyword-only width would turn its own replay into a TypeError. A
        never-shown pane defers every write, so its deferred entries carry
        the width computed here, which is the width it is shown at.
        """
        # Batch 112. Every drawn row passes here, so this is the one place
        # that can say what width the screen is currently laid out at --
        # which is what `on_resize` compares against, so a resize that does
        # not change the wrap width (a height-only drag) redraws nothing.
        self._drawn_width = self._wrap_width()
        rows = len(self.lines)
        if args:
            # Textual's own replay (or any positional caller): pass
            # through byte-identical, never merging a keyword beside it.
            # A deferred write was stored with the `scroll_end=False` the
            # branch below passes, so its replay does not scroll either.
            result = super().write(content, *args, **kwargs)
        else:
            if width is None:
                width = self._borrowed_render_width(content, **kwargs)
            # §103: never RichLog's scroll. `_after_write` follows, or
            # counts the rows for the marker, from the one flag.
            kwargs["scroll_end"] = False
            result = super().write(content, width=width, **kwargs)
        self._after_write(len(self.lines) - rows)
        return result

    def _borrowed_render_width(self, content, expand: bool = False,
                               shrink: bool = True,
                               **_ignored) -> int | None:
        """RichLog.write's render width as if this pane were on screen, or
        None when it is on screen (or there is nothing to borrow), which
        leaves RichLog to measure for itself.

        Mirrors `RichLog.write` in the pinned textual step for step:
        measure the renderable, expand or shrink it against the region,
        raise the result to min_width. A pin bump that changes that
        computation fails the row equality in
        `TestTheLiveTranscriptWritesAtTheOnScreenWidth`.
        """
        try:
            if self.scrollable_content_region.width:
                return None
            region = self._borrowed_width()
        except Exception:  # noqa: BLE001 -- unmounted; RichLog decides
            return None
        if not region:
            return None
        renderable = self._make_renderable(content)
        console = self.app.console
        options = console.options
        if isinstance(renderable, Text) and not self.wrap:
            options = options.update(overflow="ignore", no_wrap=True)
        measured = measure_renderables(console, options, [renderable]).maximum
        render_width = measured
        if expand and measured < region:
            render_width = max(measured, region)
        if shrink and measured > region:
            render_width = min(measured, region)
        return max(render_width, self.min_width)

    # -- styling -----------------------------------------------------------

    def _styles(self) -> dict:
        # Resolved per write rather than cached at mount: /theme switches
        # the palette under a live widget, and a cache would leave every
        # subsequent line in the old theme's colours.
        #
        # self.app RAISES (NoActiveAppError) rather than returning None
        # outside a running app, and widgets are built bare in tests, so
        # the guard is around the attribute access itself.
        try:
            app = self.app
        except Exception:  # noqa: BLE001 -- no running app; render unstyled
            return {}
        return themes.styles_for(app)

    def _style(self, role: str) -> str:
        return self._styles().get(role, "")

    def _syntax_theme(self) -> str:
        # The guard is at the attribute access, like _styles: self.app
        # RAISES outside a running app, and syntax_theme_for can only help
        # once it has been handed one.
        try:
            return themes.syntax_theme_for(self.app)
        except Exception:  # noqa: BLE001 -- no running app; default dark
            return "ansi_dark"

    # -- writing -----------------------------------------------------------

    def _emit(self, role: str, text: str, record: bool = True,
              links=(), opens: tuple = ()) -> None:
        """Render one entry and remember it. THE single write path.

        `links` are batch 65's click targets, remembered beside the
        entry so a `/theme` rerender arms what the live draw armed. An
        entry with none -- every role outside LINKED_ROLES, and most
        tool lines -- stores nothing.

        `opens` is §47's `(kind, call id)`, and it is kept in a SECOND
        side table rather than folded into `_links`. They are different
        kinds of target: a link opens a browser and a call opens a
        pane, and the click handler has to tell them apart anyway. Same
        keying, same two lifetimes -- `reset()` drops it, `rerender()`
        replays it -- because it is the same kind of fact ABOUT a line.

        ONE TABLE FOR BOTH KINDS since batch 98, because a thread and a
        session are the same fact about a line -- what clicking it
        opens -- and a second dict keyed by the same index would have
        been a third lifetime to keep in step with the other two.
        """
        # Batch 145. BEFORE the entry is recorded, so `_entries`,
        # the screen, `/copy` and the replay all hold the same bytes --
        # which is the obligation this method's own docstring states, now
        # also about what the text IS and not only about where it goes.
        # Fed and flushed within the call: this is a complete string, so a
        # sequence left open at the end of it was never split, and the
        # flush discards it rather than releasing it as text.
        text = self._strip(self._entry_ansi, text)
        self._entry_ansi.flush()
        if record:
            self._entries.append((role, text))
            if links:
                self._links[len(self._entries) - 1] = tuple(links)
            if opens:
                self._opens[len(self._entries) - 1] = tuple(opens)
        self._render_entry(role, text, links, opens)

    def _render_entry(self, role: str, text: str, links=(),
                      opens: tuple = (), *, closed: bool = True) -> None:
        """Draw one entry. `closed` says whether the span it belongs to has
        ENDED, and only `reflow()` ever passes False (batch 112): a resize
        mid-reasoning replays a thinking entry that is still being streamed,
        and drawing its `╰ …done thinking` there would announce an end that
        has not happened. An open ANSWER span needs nothing -- it has no
        closing furniture -- so the flag is thinking's alone."""
        if role == "user":
            # §43 (RM1). The turn's label is retired HERE and nowhere
            # else, so where the labels land is a pure function of the
            # role sequence in `_entries` -- which is what lets
            # rerender() put them exactly where the live render did.
            self._label_in_force = False
            self.write(Text.assemble(
                ("\nyou ›  ", self._style("user_label")),
                (text, self._style("user"))))
        elif role == "wake":
            # ROADMAP_v3 §49 (SS5). The harness opening a turn with a
            # background session's result. It retires the label exactly as a
            # `user` row does, for §43's reason: the answer it prompts is a
            # new turn with its own `venastine ›`, and where labels land stays
            # a pure function of the role sequence, so rerender() agrees.
            self._label_in_force = False
            self.write(Text(f"\n{text}", self._style("wake")))
        elif role == "assistant":
            self._open_label()
            # One trailing newline is dropped, exactly as a committed
            # stream chunk drops it. Rich renders a trailing newline as an
            # extra empty row, so without this a REPLAYED answer carried a
            # blank line the live render never had -- and a /theme
            # mid-session would reflow the transcript it was only meant to
            # recolour. Stripped HERE and not inside _render_blocks, which
            # is also called per committed chunk, where a second strip
            # would eat the blank line between paragraphs.
            self._render_blocks(text[:-1] if text.endswith("\n") else text)
        elif role == "diff":
            self._render_diff(text)
        elif role == "tool":
            # §43 RM1, as amended: a tool call is model output too, and on
            # a turn that OPENS with one -- the normal MCP shape, a call
            # made before any prose -- it is the turn's first output.
            # Without this the call rendered under `you ›` and the label
            # opened below it, above the prose that eventually followed.
            # The guard inside _open_label keeps the other half of the
            # §43 sentence true: a tool line INSIDE the turn, after
            # reasoning or text has already opened the label, is a no-op.
            self._open_label()
            self.write(self._linked_line(text, "tool", links, opens))
        elif role == "pipeline_tool":
            # The research pipeline's tool lines. Same kind of line and
            # the same style, deliberately NOT an opener: the run's label
            # belongs to the report, and a pipeline call is the harness
            # working, not the model answering (§43 RM1, owner decision).
            self.write(self._linked_line(text, "tool", links))
        elif role == "thinking":
            # §38. The furniture is OWNED by the renderer, not stored in
            # the entry: `_entries` keeps the model's raw reasoning, so
            # /copy gets prose rather than box-drawing characters, and a
            # replay under a new theme re-derives the bar rather than
            # replaying a string that was decorated once.
            self._open_label()
            self._write_thinking_open()
            self._write_thinking_lines(text)
            if closed:
                self._write_thinking_close()
        elif role in LINKED_ROLES:
            # `tool_error` arrives here, and needs no `links`: its text
            # is redact_secrets(str(error)) with no truncation, so the
            # URL it carries is whole and the span resolves to itself.
            self.write(self._linked_line(text, role, links))
        else:
            self.write(Text(f"     {text}", self._style(role)))

    def _linked_line(self, text: str, role: str, targets=(),
                     opens: tuple = ()) -> Text:
        """One harness-drawn line, with its URLs armed (batch 65).

        The five-space indent every one of these lines carries is inside
        the scanned text rather than prepended after, so a span's
        columns are the columns Textual dispatches a click on -- the
        offsets have to be the drawn ones or the arming lands beside the
        URL instead of on it.
        """
        out = Text(style=self._style(role))
        self._append_spans(out, f"     {text}", self._styles(),
                           block=False, links_only=True, targets=targets)
        if opens:
            self._arm_call(out, opens)
        return out

    def _arm_call(self, out: Text, opens: tuple) -> None:
        """Make the TOOL NAME on a line open what the call opened (§47,
        widened by §49 SS14).

        THE NAME, not the whole line. A tool line is `▸ name  digest`,
        and the digest is the task text -- which for a spawn is a
        sentence a reader wants to select and read, and for a session
        is the command, not a control. Arming the name keeps the
        clickable region exactly as wide as the thing it is about.

        ONE LOCATOR for both kinds. This was `_arm_spawn` and the shape
        it finds is the same either way, so a second copy for sessions
        would have been two implementations of "where does the tool
        name start" -- and the one that drifted would disarm a line
        rather than fail visibly.

        Applied AFTER the URL scan and over its own columns only, so a
        URL in the task text keeps its own target: the two never
        overlap, because the name ends before the digest begins.

        Located STRUCTURALLY rather than by the marker glyph. The `▸`
        is written by app.py and by core/replay.py as a literal and has
        no shared constant, so matching on it here would be a third
        copy -- and the shape (indent, marker, space, name, two spaces,
        digest) is what both writers actually agree on.

        A line that does not have that shape is left unarmed, which is
        what an unopenable line should be.
        """
        plain = out.plain
        marker = len(plain) - len(plain.lstrip())
        start = plain.find(" ", marker) + 1
        if not start or start >= len(plain):
            return
        end = plain.find("  ", start)
        if end < 0:
            end = len(plain.rstrip())
        if end <= start:
            return
        # A TUPLE in the metadata, which rich marshals and hands back
        # as one. The kind has to survive the round trip: the click
        # handler is the only thing that reads it, and by then the tool
        # name that decided it is long gone.
        out.stylize(Style(meta={"opens": (str(opens[0]), str(opens[1]))}),
                    start, end)

    def _open_label(self) -> None:
        """Draw this turn's `venastine ›`, once (§43, RM1).

        The label used to belong to an ANSWER span, drawn by
        _write_stream_chunk when the first committable chunk arrived. On
        a turn that thinks first -- the normal shape since §38 -- that
        put the reasoning ABOVE the label and therefore under `you ›`,
        so the transcript read as if the user had done the thinking and
        the model had answered without any.

        It is now the TURN's, opened by whichever of reasoning, text or a
        tool call comes first and retired only by the next `you ›`. A
        tool line, a diff or a system notice INSIDE the turn does not
        re-open one -- they are part of the turn the label already
        announced, and the guard below is what keeps that sentence true
        now that a tool line can open the label too. It has to be able
        to: a call made before any prose (the normal MCP shape) is the
        turn's first output, and §43's original wording left such a turn
        unlabelled until the prose followed, so the call read as if the
        user had made it. `tool_error` stays exempt on purpose -- a
        failure line is the tool's outcome rather than the model
        speaking, and the call line above it already carries the label.
        The research pipeline's tool lines never open one (they are
        `pipeline_tool`; the run's label belongs to the report). The
        cost, accepted rather than fixed: an answer resuming after a
        tool line starts directly under it, where the suppressed label
        used to supply a blank row. A separator drawn instead would be a
        second thing the live path and rerender() must agree about.
        """
        if self._label_in_force:
            return
        self.write(Text("\nvenastine ›", self._style("assistant_label")))
        self._label_in_force = True

    def _render_diff(self, block: str) -> None:
        """One `write`/`edit` diff (§41, X5).

        Every rendered row is PADDED to the full width and written with an
        explicit `width=`, and both halves are load-bearing. RichLog
        otherwise raises the render width to `min_width` and
        `Strip.adjust_cell_length` pads the tail with an UNSTYLED segment,
        so the background would stop at the last character of the source
        line instead of at the edge of the row -- which is the difference
        between a marked line and a coloured word.

        Wrapping is ours for §38's reason: Rich would soft-wrap the row and
        the padding would reach the first rendered line only, leaving a
        wrapped addition half green.
        """
        path, rows = diffs.parse(block)
        if not path and not rows:
            return
        styles = self._styles()
        total = self._wrap_width()
        gutter_width = max((len(gutter) for _k, gutter, _t in rows), default=0)

        self._write_padded(f"{DIFF_INDENT} {path}",
                           styles.get("diff_header", ""), total)
        for kind, gutter, text in rows:
            column = (_ELIDE_GUTTER if kind == diffs.ELIDED else gutter)
            prefix = (f"{DIFF_INDENT}{_DIFF_MARKS[kind]} "
                      f"{column.rjust(gutter_width)}{diffs.GUTTER_SEP}")
            blank = " " * len(prefix)
            style = styles.get(_DIFF_ROLES[kind], "")
            body = text.replace("\t", DIFF_TAB)
            for index, chunk in enumerate(
                    diffs.wrap_source(body, total - len(prefix) if total else 0)):
                self._write_padded((prefix if index == 0 else blank) + chunk,
                                   style, total)

    def _write_padded(self, text: str, style: str, total: int) -> None:
        """One rendered row, filled to `total` columns so its background
        covers the whole line. `total` of 0 means the widget could not be
        measured (unmounted, or built bare in the suite), where the row is
        written as it stands rather than raising -- `_styles`' guard rule
        applied to geometry."""
        if not total:
            self.write(Text(text, style))
            return
        # Padded in cells (#224, batch 214): `ljust` counts characters,
        # so a row of double-width text overshot `total` and wrapped.
        self.write(Text(text + " " * max(0, total - cell_len(text)), style),
                   width=total)

    def _render_blocks(self, text: str, *, line_start: bool = True) -> None:
        """The assistant body: fenced code highlighted, everything else
        plain. Shared by a replayed entry and a committed stream chunk, so
        the two cannot render the same text differently.

        `line_start=False` says this chunk begins in the MIDDLE of a line,
        so nothing that depends on where a line starts may fire on its
        first line. Two callers want it and both were bugs without it: a
        streamed fragment whose wrap boundary fell just before a `# `
        token rendered as a heading and swallowed the hash, which a
        `/theme` replay then put back; and a chunk the cap released
        because HOLD_LIMIT expired, which is a line the cap gave up on
        rather than a construct.

        The newline trimming around a fence is what makes that sharing
        exact rather than approximate. A `Syntax` renderable occupies its own
        rows, so the newline that ends the ``` line is structural, not a
        blank line -- but Rich renders it as an extra empty row when it
        lands at the edge of an adjacent plain block. A streamed answer
        never sees those newlines (they are consumed as the committed
        chunk's own terminator), so without this a replay of the same
        answer grew a blank row per code block, and a /theme mid-session
        reflowed a transcript it was only meant to recolour.
        """
        blocks = markdown.split_blocks(text)
        for index, block in enumerate(blocks):
            # Batch 53. `isinstance(block, tuple)` still asks exactly the
            # question §26 asked -- "does this block occupy its own rows"
            # -- because both block kinds are tuple subclasses. That is
            # what keeps the trimming below ONE rule for the two of them
            # rather than a second branch to be kept in step.
            if isinstance(block, markdown.CodeBlock):
                self.write(Syntax(block.code, block.language or "text",
                                  theme=self._syntax_theme(),
                                  word_wrap=True,
                                  indent_guides=False))
                continue
            if isinstance(block, markdown.TableBlock):
                self._render_table(block)
                continue
            body = block
            if index and isinstance(blocks[index - 1], tuple) \
                    and body.startswith("\n"):
                body = body[1:]
            if index + 1 < len(blocks) and isinstance(blocks[index + 1], tuple) \
                    and body.endswith("\n"):
                body = body[:-1]
            # Only the FIRST block can begin mid-line; everything after a
            # renderable block starts where that block ended.
            self.write(self._inline_text(
                body, line_start=line_start and index == 0))

    def _inline_text(self, body: str, *, line_start: bool = True) -> Text:
        """A plain stretch of an answer, with its inline marks painted.

        The marks are the RENDERER's, exactly as the thinking bar and the
        diff's gutter are: `_entries` keeps the markdown the model wrote,
        so `/copy` hands back `**bold**`, `- ` and the brackets of a link,
        and a replay under a new theme re-derives the weight rather than
        replaying something decorated once.

        Line by line, because a heading, a list item and the indent rule
        are all properties of a LINE and `tui/markdown.py` is where that
        is decided. The newlines are put back here so the block still
        reaches Rich as one `Text` and wraps as one flow -- which is what
        `markdown.width_split` is measuring against.

        A LIST ITEM is the one line this widget wraps itself (batch 58).
        Rich has no hanging indent -- `Text` has none and `Padding`
        indents the first row too -- so the item's body is pre-wrapped
        through `markdown.wrap_display` at the width left after its
        marker, and every row after the first is padded to the column the
        marker's own text starts at. It is the same reason `_render_diff`
        and the thinking bar pre-wrap, and it is why the cap holds an item
        until its newline: a fragment committed without its marker could
        never be indented afterwards.

        With no measurable width -- unmounted, or built bare in the suite
        -- nothing is pre-wrapped and the item draws flat, which is
        `_write_padded`'s guard rule applied to the same geometry.
        """
        styles = self._styles()
        base = styles.get("assistant", "")
        out = Text(style=base)
        width = self._wrap_width()
        for index, line in enumerate(body.split("\n")):
            if index:
                out.append("\n")
            block = line_start or index > 0
            item = markdown.list_item(line) if block else None
            if item is None:
                self._append_spans(out, line, styles, block=block)
                continue
            prefix, content, indent = item
            out.append(prefix, styles.get(markdown.BULLET) or None)
            rows = markdown.wrap_display(content, width - indent) \
                if width > indent else [content]
            for row_index, row in enumerate(rows):
                if row_index:
                    out.append("\n" + " " * indent)
                self._append_spans(out, row, styles, block=False)
        return out

    def _append_spans(self, out: Text, line: str, styles: dict, *,
                      block: bool, links_only: bool = False,
                      targets=()) -> None:
        """One line's spans, appended to `out` in their palette roles.

        A LINK span is the one that carries more than a style. Its text is
        the URL -- the grammar guarantees that, which is the whole security
        rule: there is no label to hide a target behind, so the only thing
        a click can open is the thing the reader is looking at. The URL
        rides along as style METADATA, which `on_click` reads back.

        Metadata rather than textual's `@click` action string, and the
        difference is not stylistic: an action string is PARSED, so
        building one out of model output would be an injection grammar fed
        by the model. A plain key is data all the way through.

        `links_only` picks the other scanner (batch 65): a harness-drawn
        line gets URLs and no other mark, because it is a digest rather
        than prose. Both scanners are normalised to `(text, role,
        target)` here so that the metadata attach below stays a SINGLE
        line -- it is the security-critical one, and two copies of it
        drifting apart is the shape this project keeps recording.

        For prose the target IS the span, which is batch 58 unchanged.
        `targets` is how a TRUNCATED tool line resolves to the URL it
        was cut from, under the rules `markdown.link_spans` states.
        """
        spans = markdown.link_spans(line, targets=targets) if links_only \
            else ((text, role, text)
                  for text, role in markdown.inline_spans(line, block=block))
        for span, role, target in spans:
            if role == markdown.LINK:
                out.append(span, Style.parse(styles.get(role) or "")
                           + Style(meta={"url": target}))
                continue
            out.append(span, styles.get(role) if role else None)

    def _render_table(self, block) -> None:
        """One markdown table (batch 53).

        A `rich.table.Table` rather than characters we lay out ourselves,
        for the reason `Syntax` is a `Syntax`: `RichLog.write` takes any
        renderable, so the alignment, the column widths and the wrapping
        inside a cell are Rich's problem and stay right at any terminal
        size. Textual's own `Markdown` cannot be used here -- it is a
        Widget, not a renderable, so reaching for it means replacing the
        transcript rather than rendering into it.

        EVERY CELL IS A `Text`, header cells included. A bare `str` handed
        to a Table is parsed for console markup by the console that renders
        it, and the RichLog's own `markup=False` does not reach inside a
        renderable. Measured against the pinned Rich, both halves bite:

          - `[bold]x` renders as `x`. The tag is SWALLOWED, silently, and
            a cell describing a style, a Textual selector or a log line
            loses part of itself with nothing raised.
          - `a[/]b` raises `MarkupError`, which is batch 42's RA1 -- the
            failure where a modal was pushed, never drew, and left a
            worker waiting on a dismissal that could not come. Here it
            would take down the turn that was answering.

        `[1, 2]` survives, which is why the rule has to be about the TYPE
        rather than about scanning for brackets: the shapes that fail are
        not the ones a reader expects to be dangerous.

        Cells are rendered with `line_start=False` (batch 58). A cell is a
        fragment rather than a line, so a cell reading `- 3` is a minus
        three and not a bullet, and one indented four spaces is a padded
        column rather than a code sample.

        Written with an explicit `width=` when the widget can be measured,
        following the diff's discipline: it is the same number the text
        pre-wrap uses, so a table and the paragraph above it break at one
        width rather than two.
        """
        styles = self._styles()
        table = Table(box=TABLE_BOX,
                      border_style=styles.get("table_border") or None,
                      header_style=styles.get("table_header") or None)
        for header, align in zip(block.headers, block.aligns):
            table.add_column(
                self._inline_text(header, line_start=False), justify=align)
        for row in block.rows:
            table.add_row(*(self._inline_text(cell, line_start=False)
                             for cell in row))
        width = self._wrap_width()
        if width:
            self.write(table, width=width)
        else:
            self.write(table)

    # -- links (batch 58) ---------------------------------------------------

    def on_click(self, event) -> None:
        """CTRL+click a URL to open it, or a spawn to read its run.

        Ctrl rather than a bare click, which is the terminal's own
        convention for a link and also the reason a click while reading
        cannot launch a browser by accident.

        The target is read back out of the style METADATA the span was
        drawn with, so what opens is what was underlined, which is what
        the reader saw. `markdown.clickable` is re-asked here rather than
        trusted from render time: the styles in a `RichLog` outlive the
        text that produced them, and a check at the point of ACTION is
        the one that governs.

        Textual dispatches this by position, so a click one column off the
        URL carries no metadata and does nothing.
        """
        if not getattr(event, "ctrl", False):
            return
        style = getattr(event, "style", None)
        meta = getattr(style, "meta", None) or {}
        url = meta.get("url")
        if url:
            self.open_url(url)
            return
        # §47. The same gesture, a different kind of target: a URL
        # leaves for a browser, a call opens a pane. One key each
        # rather than one key with two meanings, so the branch here
        # reads as what it is.
        #
        # THE TWO PANE TARGETS SHARE A KEY, and that is not the same
        # compromise: a thread and a session are both "open this in the
        # viewer", the gesture is identical, and the kind rides in the
        # value where the app can branch on it once. What the paragraph
        # above refuses is a key that sometimes means a browser.
        #
        # POSTED rather than resolved: the transcript knows which CALL
        # drew the line and nothing about what it made -- the line is
        # drawn before the child thread or the session's result exists.
        opens = meta.get("opens")
        if opens:
            self.post_message(CallSelected(str(opens[0]), str(opens[1])))

    def open_url(self, url) -> None:
        """Hand `url` to the platform's browser, off the UI thread.

        A thread worker for the reason every other outward call in this
        app uses one: `webbrowser.open` can block while a cold browser
        starts, and the UI thread is drawing a live stream.

        SILENT on success -- the browser appearing is the confirmation,
        and a transcript line would call `flush_stream()` and close a
        live answer span in the middle of a turn. A failure is a toast,
        which is the vocabulary `tui/app.py` already uses for a turn that
        did not survive.
        """
        if not markdown.clickable(url):
            return

        # ROADMAP_v3 §79. In a browser tab (Textual's web driver) the
        # platform's browser is the SERVER's: `webbrowser.open` there opens
        # nothing the reader can see and reports failure. The driver sends
        # the URL to the reader's own browser instead, and the tab opening is
        # the confirmation, as it is here.
        if self.app.is_web:
            self.app.open_url(url)
            return

        def work() -> None:
            try:
                opened = webbrowser.open(url)
            except Exception:  # noqa: BLE001 -- reported, never fatal
                opened = False
            if not opened:
                self.app.call_from_thread(
                    self.app.notify,
                    f"Could not open {url}", severity="warning")

        self.run_worker(work, thread=True, exit_on_error=False,
                        name="open-url")

    def write_user(self, text: str) -> None:
        self.flush_stream()
        self._emit("user", text)

    def write_system(self, text: str) -> None:
        self.flush_stream()
        self._emit("system", text)

    def write_error(self, text: str) -> None:
        self.flush_stream()
        self._emit("error", text)

    def write_role(self, role: str, text: str, links=(),
                   opens: tuple = ()) -> None:
        """Write a line in an arbitrary palette role (§26).

        Exists so the research view can style a pass boundary, a tool call
        and a failed tool differently without Transcript growing a method
        per event kind -- the roles already live in one table, and this is
        the accessor for it.

        `links` is batch 65's, and it is ignored for every role outside
        LINKED_ROLES rather than refused: a caller that has candidates
        should not have to know which roles use them. `opens` is §47's
        and follows the same rule -- only a `tool` line arms it,
        because only a tool call opens a run or a session.
        """
        self.flush_stream()
        self._emit(role, text, links=links, opens=opens)

    def write_answer(self, text: str) -> None:
        """A model answer that did not arrive as a stream (a one-shot turn,
        a research report). Same rendering as a flushed stream, so the two
        do not diverge in label, colour or fence handling."""
        self.flush_stream()
        self._emit("assistant", text)

    # -- streaming ---------------------------------------------------------

    def _region_width(self) -> int:
        """This pane's scrollable width -- or, while `#pane` hides it, the
        width of the pane the switcher is showing instead (§47).

        A hidden widget has no region, so it measures 0 and RichLog floors
        the write to min_width (78). Both panes are written while hidden:
        the viewer is painted before the switcher shows it, and a running
        turn goes on writing to the live transcript while a stored run is
        being read. RichLog stores Strips, so a row drawn at 78 stays at 78
        after the pane comes back -- the answer down the left half of a
        wide panel, healed only by a restart's replay.

        Equal by construction rather than by hope: every pane in the
        switcher is the same box in app.tcss (`border: solid`,
        `padding: 0 1`) and RichLog is `overflow-y: scroll`, so the
        scrollbar gutter is the same on all of them.
        `test_the_panes_measure_the_same_width_when_shown` holds that, and
        it asks the switcher for its children rather than naming them --
        there were two when this was written, three after §49's SS14 and
        four after §55's TR10, and the sentence above was the one that had
        to keep up. Measured at every write, so there is nothing to set
        when the viewer opens, nothing to clear when it closes, and a
        resize with the viewer up is simply the next measurement.

        Raises where the widget cannot be measured at all (built bare in the
        suite); callers guard, as `_wrap_width` always has.
        """
        return self.scrollable_content_region.width or self._borrowed_width()

    def _borrowed_width(self) -> int:
        """The on-screen sibling's width while the switcher hides this pane,
        or 0 when there is no such sibling to measure."""
        parent = self.parent
        if not isinstance(parent, ContentSwitcher):
            return 0
        shown = parent.visible_content
        if shown is self or not isinstance(shown, Transcript):
            return 0
        return shown.scrollable_content_region.width

    def _wrap_width(self, prefix: str = "") -> int:
        """Usable text columns for one rendered row, or 0 when there is
        nothing to measure.

        RichLog.write's OWN computation, reproduced rather than
        approximated: it shrinks a renderable to
        `scrollable_content_region.width` and then raises the result to
        `min_width`, which defaults to 78 and is therefore the number that
        actually decides where a line breaks in a sidebar-narrowed
        transcript. Guessing instead (`content_size.width`, minus a column
        for safety) wrapped a streamed answer ~15 columns narrower than the
        same text replayed by rerender() -- so a /theme mid-session visibly
        reflowed the conversation, which is the one thing a pre-wrap must
        not do. The region is read through `_region_width`, so a pane the
        switcher is hiding pre-wraps at the width it will be shown at.

        A widget has no size before mount and is built bare throughout the
        suite, so the guard is around the measurement itself, for the same
        reason _styles' is.
        """
        try:
            width = max(self._region_width(), self.min_width)
        except Exception:  # noqa: BLE001 -- unmounted; the newline rule alone
            return 0
        width -= len(prefix)
        return width if width >= MIN_WRAP_WIDTH else 0

    @staticmethod
    def _split_committable(pending: str, width: int,
                           *, marks: bool = False,
                           block: bool = True) -> tuple[str, str]:
        """Split `pending` into (commit now, keep buffered).

        The two rules from the class docstring. The over-long-token branch
        is the third case they imply: a run of more than one row with no
        space in it (a URL) would otherwise be held until a newline
        arrived, so it is cut at the row boundary -- which is what Rich's
        own wrapping does with a word too long for the line.

        `marks` measures the width rule in RENDERED cells rather than in
        source characters (batch 53), which is what an answer carrying
        `**bold**` needs: the mark is four cells narrower drawn than
        written, so a source-column cut lands where Rich would not have
        wrapped and the streamed rows stop matching the ones rerender()
        draws from the same text. OFF by default, and the default is the
        answer for `thinking_delta`: reasoning is rendered as prose, marks
        and all, so measuring it as anything else would be describing a
        rendering that does not happen.

        `block` is `markdown.inline_spans`' and travels with `marks`: when
        the pending text is the tail of a line already partly drawn, its
        leading spaces are not an indent, so the indent rule must not
        decide the measurement here when it will not decide the drawing
        there.
        """
        cut = pending.rfind("\n")
        if cut != -1:
            return pending[:cut + 1], pending[cut + 1:]
        if not width:
            return "", pending
        if marks:
            return markdown.width_split(pending, width, block=block)
        return markdown.plain_split(pending, width)

    def stream_delta(self, delta: str) -> None:
        self._arm_retraction()
        # Batch 145. AT INGRESS, before `_pending` holds it: the
        # commit rules below measure this buffer in rendered cells, and an
        # escape sequence counted as cells is a row that wraps early.
        # Measured: `display_len` read 10 for text whose visible width is
        # 6, so stripping here also corrects arithmetic that was wrong.
        self._pending += self._strip(self._answer_ansi, delta)
        self._commit_ready()

    def _arm_retraction(self) -> None:
        """Remember where the span now starting begins (batch 113).

        Called by both delta entry points and idempotent within a span,
        so interleaved reasoning -- which closes an open ANSWER without
        flushing -- keeps one mark across all the entries of one model
        call. `flush_stream` is what clears it.
        """
        if self._retract_mark is None:
            self._retract_mark = len(self._entries)

    def _commit_ready(self) -> None:
        """Write whatever of the pending stream can safely be drawn now.

        Loops because one delta can make several rows committable at once
        -- a paragraph arriving in one chunk, or a buffer that has been
        held back behind a closing fence.

        §38 held the whole chunk while a ``` fence was open. Batch 53 turns
        that single rejection into `markdown.safe_commit_limit`, a CAP over
        four constructs -- an open fence, a table, a heading, an unclosed
        inline mark -- because the reason was never about fences: RichLog
        appends and cannot rewrite a drawn row, so anything committed in
        halves renders as its own source and can never be put right.

        A cap is strictly better than the rejection it replaces: a
        paragraph sharing a buffer with a fence used to wait for the fence
        to close, and now streams. Where the construct starts the buffer,
        the cap is 0 and nothing commits -- which is what keeps §38's two
        fence pins saying what they always said.

        Batch 58 adds the fifth construct (a list item) and the ceiling.
        `commit_span`'s second value says the cap gave up on a line-scoped
        hold because HOLD_LIMIT expired, and it reaches the renderer as
        `line_start=False`: the line is no longer a heading or a list item
        on EITHER path, so the rows it is drawn in are the rows the replay
        will draw. Without that a model could hold the screen indefinitely
        by never sending a newline.

        BATCH 112 ADDS A THIRD RULE: A CUT THAT KEEPS NOTHING BACK COMMITS
        NOTHING (TECHNICAL_DEBT 24). The width rule can drain the buffer,
        in exactly one shape -- `width_split`/`plain_split` cut after the
        last space that fits, and when that space is the buffer's final
        character (a row that filled the width exactly, then a space that
        overflows by its own cell) the cut is the whole of it. Committing
        then buys nothing, because nothing is held back; and if the
        model's NEXT delta opens with the newline, the newline rule
        commits a chunk that is only `"\\n"` and both draw paths render it
        as a blank row the replay does not have (measured: an answer drew
        5 rows live and 4 replayed). Holding the row until the next delta
        or the flush puts the newline in the SAME chunk, where it simply
        ends the line -- which is what `plain_wrap`'s own docstring
        already says about the replay side of this shape.

        `limit >= len(self._pending)` is the half that is easy to drop:
        the split is handed the CAPPED prefix, so a drained prefix is not
        a drained buffer. Without it a paragraph sitting in front of a
        held table would wait for the table to close, which is precisely
        the regression the cap was built to remove.
        """
        width = self._wrap_width()
        while True:
            limit, forced = markdown.commit_span(
                self._stream_text, self._pending)
            mid_line = bool(self._stream_text) \
                and not self._stream_text.endswith("\n")
            chunk, rest = self._split_committable(
                self._pending[:limit], width, marks=True,
                block=not mid_line)
            if not chunk:
                return
            if not chunk.endswith("\n") and not rest \
                    and limit >= len(self._pending):
                return
            self._pending = rest + self._pending[limit:]
            self._write_stream_chunk(chunk, line_start=not (mid_line or forced))

    def _write_stream_chunk(self, chunk: str, *,
                            line_start: bool = True) -> None:
        if not self._stream_open:
            self.end_thinking()
            self._open_label()
            self._entries.append(("assistant", ""))
            self._stream_open = True
        self._stream_text += chunk
        self._entries[-1] = ("assistant", self._stream_text)
        # Exactly one trailing newline is dropped: the chunk ENDS at a row
        # boundary, and RichLog already starts a new row per write, so
        # keeping it would insert a blank row per committed chunk. A chunk
        # that is only a newline is the blank line between paragraphs and
        # still has to draw one.
        body = chunk[:-1] if chunk.endswith("\n") else chunk
        if body:
            self._render_blocks(body, line_start=line_start)
        else:
            self.write(Text("", self._style("assistant")))

    def flush_stream(self) -> str:
        """Commit whatever is left of the stream and close the span.

        Returns everything the span committed (empty when there was
        nothing), so the app can track the last response for /copy without
        keeping a second buffer beside this one. Closes an open thinking
        span first, which is what gives every write_* path below the right
        ordering for free.
        """
        self.end_thinking()
        text = self._close_answer()
        # Batch 113. A flush ENDS the retractable region: what it just
        # committed belongs to a model call that finished, and the next
        # delta will arm a new mark where its own span begins.
        self._retract_mark = None
        return text

    def _close_answer(self) -> str:
        """flush_stream without the thinking half.

        The split is not cosmetic: _write_thinking_chunk has to close an
        open ANSWER before it draws, and routing that through flush_stream
        would re-enter end_thinking at a point where _thinking_pending
        already holds the remainder of the chunk being committed -- which
        emits that remainder as a second, standalone thinking entry and
        then drops it.
        """
        # Batch 145. The span is over, so a sequence still open was never
        # going to be completed by a later delta. Discarded rather than
        # released (`release_unterminated=False`), and discarded HERE
        # rather than left in place, because a carry that outlived its span
        # would prepend itself to the next one's first delta and eat a
        # character of it -- which is the measurement in `_new_strippers`,
        # arriving between two spans instead of between two streams.
        self._answer_ansi.flush()
        if not self._pending and not self._stream_open:
            return ""
        residual, self._pending = self._pending, ""
        if not self._stream_open:
            # Nothing reached the screen -- an answer short enough that no
            # commit boundary was ever crossed. Rendered through _emit so
            # it is byte-identical to write_answer's one-shot path.
            self._emit("assistant", residual)
            return residual
        if residual:
            # Read BEFORE the append, for _commit_ready's reason: the
            # flush draws the tail of a line the stream may already have
            # drawn part of, and that tail is not the start of one.
            line_start = not self._stream_text \
                or self._stream_text.endswith("\n")
            self._stream_text += residual
            self._entries[-1] = ("assistant", self._stream_text)
            self._render_blocks(residual, line_start=line_start)
        text = self._stream_text
        self._stream_open = False
        self._stream_text = ""
        return text

    # -- thinking (§38) ----------------------------------------------------

    def _write_thinking_open(self) -> None:
        self.write(Text(f"{THINKING_INDENT}{THINKING_OPEN}",
                        self._style("thinking")))

    def _write_thinking_close(self) -> None:
        self.write(Text(f"{THINKING_INDENT}{THINKING_CLOSE}",
                        self._style("thinking")))

    def _write_thinking_lines(self, text: str) -> None:
        """One bar-prefixed row per RENDERED row.

        RichLog's own soft wrap would put the bar on the first row of a
        wrapped line and nothing on the rest, so every source line is cut
        into rows here, at `_wrap_width`'s width after the bar, by
        `markdown.plain_wrap` -- `plain_split`'s rule, the one
        `thinking_delta` commits by.

        It has to happen HERE and not only in `thinking_delta`, because two
        callers hand this lines longer than a row: a replay (`rerender()`, a
        resumed thread, the thread viewer) passes the whole entry, and the
        newline rule commits everything through the last newline uncut.
        Both drew their continuation rows with no bar -- visible in any
        restarted session with long reasoning. A chunk `thinking_delta` has
        already cut fits one row and passes through as it was.
        """
        width = self._wrap_width(THINKING_INDENT + THINKING_BAR)
        lines = text.split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        style = self._style("thinking")
        for line in lines:
            for row in markdown.plain_wrap(line, width):
                self.write(Text(f"{THINKING_INDENT}{THINKING_BAR}{row}",
                                style))

    def thinking_delta(self, delta: str) -> None:
        self._arm_retraction()
        # Batch 145, and `stream_delta`'s comment. Its own
        # stripper, because the two spans interleave -- see
        # `_new_strippers` for what a shared one was measured to do.
        self._thinking_pending += self._strip(self._thinking_ansi, delta)
        self._commit_thinking_ready()

    def _commit_thinking_ready(self) -> None:
        """`_commit_ready` for the reasoning span, and split out of
        `thinking_delta` for its reason: `reflow()` has to re-commit a
        buffer nothing has added to."""
        width = self._wrap_width(THINKING_INDENT + THINKING_BAR)
        while True:
            chunk, rest = self._split_committable(self._thinking_pending, width)
            if not chunk:
                return
            # A cut that keeps nothing back commits nothing, for
            # _commit_ready's reason (TECHNICAL_DEBT 24) -- and here with
            # no `limit` clause beside it, because this path has no
            # commit cap and the buffer IS the whole of what was offered.
            # Measured before the fix: a streamed span drew 7 rows where
            # the replay drew 6, the extra one a bar with nothing beside it.
            if not chunk.endswith("\n") and not rest:
                return
            self._thinking_pending = rest
            self._write_thinking_chunk(chunk)

    def _write_thinking_chunk(self, chunk: str) -> None:
        if not self._thinking_open:
            self._close_answer()
            # §43 (RM1). ABOVE the opening delimiter: on a turn that
            # thinks before it answers this is where the label is drawn,
            # and it is the whole point of the change.
            self._open_label()
            self._write_thinking_open()
            self._entries.append(("thinking", ""))
            self._thinking_open = True
        self._thinking_text += chunk
        self._entries[-1] = ("thinking", self._thinking_text)
        self._write_thinking_lines(chunk)

    def end_thinking(self) -> str:
        """Close the thinking span, if one is open. Idempotent: every
        non-thinking event calls it, and most of them find nothing."""
        # Batch 145, for `_close_answer`'s reason. Before the early
        # return, so an idempotent call that finds no span still clears a
        # carry -- `flush` on an empty stripper costs nothing, which is
        # what lets this sit in front of the cheap exit.
        self._thinking_ansi.flush()
        if not self._thinking_open and not self._thinking_pending:
            return ""
        residual, self._thinking_pending = self._thinking_pending, ""
        if not self._thinking_open:
            self._emit("thinking", residual)
            self._thinking_text = ""
            return residual
        if residual:
            self._thinking_text += residual
            self._entries[-1] = ("thinking", self._thinking_text)
            self._write_thinking_lines(residual)
        self._write_thinking_close()
        text = self._thinking_text
        self._thinking_open = False
        self._thinking_text = ""
        return text

    # -- replay ------------------------------------------------------------

    def reset(self) -> None:
        """Empty the transcript — screen AND entry log (§27).

        NOT rerender()'s clear(): that one deliberately keeps `_entries` so
        it can redraw them under a new theme. Resuming a thread has to drop
        them, or the previous conversation stays on screen (bug 1) and,
        less visibly, `/copy all` and the next `/theme` replay both keep
        handing back a thread the session has left.

        The pending stream buffer goes too. A resume cannot happen mid-turn
        (`_busy` refuses), so anything buffered here belongs to the thread
        being left. §38's open-span flags go with it for the same reason:
        a span left open would put the next thread's first chunk into the
        previous thread's entry.
        """
        self._pending = ""
        self._stream_open = False
        self._stream_text = ""
        self._thinking_pending = ""
        self._thinking_open = False
        self._thinking_text = ""
        # §43 (RM1). Same reasoning as the open-span flags: a label left
        # in force would make the next thread's first turn the only one
        # in the session with no `venastine ›`.
        self._label_in_force = False
        self._entries.clear()
        # Batch 113, on the open-span flags' list and for their reason: a
        # mark left pointing into an emptied log would have the next
        # retraction truncate to an index that no longer means anything.
        self._retract_mark = None
        # Batch 145, on the same list and for the same reason twice over: a
        # carry left behind would put the previous thread's unterminated
        # sequence in front of this one's first delta, and a count left
        # behind would be reported against a thread that did not produce it.
        self._new_strippers()
        # Batch 65, and the same sentence as the line above it: a click
        # target left behind would belong to a thread that is no longer
        # on screen, and index N would then arm the NEXT thread's Nth
        # line with the previous one's URL.
        self._links.clear()
        # §47, on `_links`' list for its reason: keyed by entry index,
        # so a table that outlived its entries would arm the NEXT
        # thread's Nth line with the previous thread's run.
        self._opens.clear()
        self.clear()
        if not self._redrawing:
            # §103. A pane emptied for something NEW -- a resumed thread,
            # a viewer opened on another run -- starts at the bottom,
            # following, with nothing selected. Inside `keeping_place` the
            # same reset is a repaint of what the reader is looking at, and
            # that restores all three itself.
            self._following = True
            self._unseen = 0
            self._show_marker()
            self._drop_selection()

    def opens_at(self, index: int) -> tuple:
        """The `(kind, call id)` recorded for entry `index`, or `()`
        (§47, widened by §49 SS14).

        An accessor because the app resolves at press time and has no
        business reading a private table -- and because `_opens` is
        keyed by entry index, which is this widget's own bookkeeping.
        """
        return self._opens.get(index, ())

    def rerender(self) -> None:
        """Redraw every entry under the current theme.

        RichLog stores rendered segments, not source, so a theme switch
        cannot restyle what is already on screen -- without this, /theme
        would leave the session split between two palettes at the exact
        line the command was typed.

        The flush is what makes this safe to call from a COMMAND and unsafe
        to call from an event: it closes an open answer span, so a resize
        routed here mid-turn would split the live answer into two entries
        under two `venastine ›` labels. `reflow()` below is the route that
        does not (TECHNICAL_DEBT 23).
        """
        self.flush_stream()
        # §103. /theme still lands at the bottom, but now because it is
        # typed at the prompt and a submit follows (SV1), not because the
        # replay scrolled: a redraw keeps the place of a reader who
        # scrolled up, whoever started it.
        with self.keeping_place():
            self._replay()

    def _replay(self) -> None:
        """Draw `_entries` from an empty screen. The shared half of
        `rerender()` and `reflow()`, which differ only in what they do to
        an open span before calling it."""
        self.clear()
        # §43 (RM1). The screen is empty, so no label is in force; the
        # loop below re-derives every one of them from the role sequence
        # exactly as the live path did.
        self._label_in_force = False
        last = len(self._entries) - 1
        for index, (role, text) in enumerate(self._entries):
            # Batch 65: the targets too, or a /theme would silently
            # disarm every long URL in the session -- the line would
            # look identical and stop being clickable, which is the
            # kind of loss only the pointer can find.
            # §47's side table too, for batch 65's reason one table
            # over: a /theme that dropped it would leave every spawn
            # line looking identical and silently unopenable.
            self._render_entry(role, text,
                               self._links.get(index, ()),
                               self._opens.get(index, ()),
                               closed=not (self._thinking_open
                                           and index == last))

    # -- reflow on resize (TECHNICAL_DEBT 23, batch 112) --------------------

    def on_resize(self, _event) -> None:
        """Coalesce a redraw at the new width.

        RichLog renders at WRITE time and stores Strips, so nothing already
        drawn re-wraps by itself: widen a terminal mid-session and every row
        drawn before the drag keeps the width it was drawn at while new rows
        use the full panel. Measured before the fix: rows 114 wide against a
        198-column panel.

        Two guards, both load-bearing. A `Resize` also arrives for a HEIGHT
        change, which moves no wrap, so the redraw is keyed on
        `_wrap_width()` changing rather than on the event. And a width of 0
        is "cannot be measured" (a widget before mount, a bare-built one in
        the suite), never a real narrow pane -- a hidden pane measures its
        on-screen sibling through `_region_width` and DOES reflow, which is
        batch 90's fix and the reason this cannot simply skip hidden panes.
        """
        if self._following:
            # §103. A pane that got SHORTER while following is no longer
            # at its bottom and nothing scrolled to say so -- `scroll_y`
            # did not change, so `watch_scroll_y` never ran. The prompt's
            # suggestion panel opening is the everyday case.
            self._schedule_end()
        width = self._wrap_width()
        if not width or width == self._drawn_width:
            return
        if self._reflow_timer is not None:
            self._reflow_timer.stop()
        self._reflow_timer = self.set_timer(REFLOW_DEBOUNCE_S, self.reflow)

    def reflow(self) -> None:
        """Re-lay the whole transcript at the current width, WITHOUT closing
        an open span.

        That is the whole difference from `rerender()`, and it is the reason
        item 23 stayed open: a replay that flushes first would end the
        answer being streamed and start the next chunk as a second entry
        under a second label, which is what §38's one-entry-per-span rule
        exists to prevent.
        """
        if not self._wrap_width():
            return
        fraction, _ = self._scroll_fraction()
        # §103. What stood here turned RichLog's `auto_scroll` off for the
        # redraw, because its deferred scroll_end would overwrite the
        # position a frame later. It is off for good now, and the FOLLOW
        # FLAG says what "at the bottom" means rather than the position
        # does: a reader one row up is a reader who scrolled up. The
        # redraw is fenced so the rows it draws again are not counted as
        # new output, and the reader's place is put back after it.
        following = self._following
        held = self._held_selection()
        self._redrawing += 1
        try:
            self._uncommit_partial_line()
            self._replay()
            # AND COMMIT AGAIN AT THE NEW WIDTH, which is not tidying: the
            # line handed back above is usually the whole of an open span
            # (a model sends a paragraph before it sends a newline), so a
            # replay on its own would leave the reader watching their
            # half-written answer disappear until the next delta arrived.
            # These re-cut it at the width now in force and put it back.
            self._commit_ready()
            self._commit_thinking_ready()
        finally:
            self._redrawing -= 1
        # Both restores are IMMEDIATE, so the position is current and the
        # flag can be read straight back off it.
        self._restore_scroll(fraction, following)
        self._sync_follow()
        # A new width re-wraps every row, so a selection is cleared here
        # unless nothing it covered moved (SV2).
        self._settle_selection(held)

    def _uncommit_partial_line(self) -> None:
        """Give an open span's half-drawn line back to its pending buffer.

        Without this the replay draws `_stream_text` whole -- ending in the
        middle of a line -- and the next committed chunk is a separate
        `write()` and therefore a separate ROW, so the join lands mid-row at
        the new width and the seam is visible for the rest of the answer.
        Handing the tail back means the next commit re-cuts it at the width
        now in force.

        `_entries` moves with it. Pending text has never been in the entry
        log, so keeping the two in step is what lets a `/copy` or a `/theme`
        in the same window agree with the screen; the flush appends the
        residual back at the end of the span, exactly as it always has.

        If the tail was the whole entry, the entry goes: an empty assistant
        entry would replay as a row nothing wrote, and `_open_label`'s guard
        means the next chunk re-opening the span draws the same single
        label. The two branches cannot both fire -- opening either span
        closes the other -- and both are written because the state is
        per-span and reading one to decide the other is how they drift.
        """
        if self._stream_open:
            tail = self._stream_text.rsplit("\n", 1)[-1]
            if tail:
                self._stream_text = self._stream_text[:-len(tail)]
                self._pending = tail + self._pending
                if self._stream_text:
                    self._entries[-1] = ("assistant", self._stream_text)
                else:
                    self._drop_last_entry()
                    self._stream_open = False
        if self._thinking_open:
            tail = self._thinking_text.rsplit("\n", 1)[-1]
            if tail:
                self._thinking_text = self._thinking_text[:-len(tail)]
                self._thinking_pending = tail + self._thinking_pending
                if self._thinking_text:
                    self._entries[-1] = ("thinking", self._thinking_text)
                else:
                    self._drop_last_entry()
                    self._thinking_open = False

    def _drop_last_entry(self) -> None:
        """Remove the final entry and the side-table rows keyed to it.

        Both tables are keyed by INDEX, and the index this frees is the one
        the next appended entry takes -- so a row left behind would arm an
        unrelated line with someone else's URL or someone else's call."""
        index = len(self._entries) - 1
        self._entries.pop()
        self._links.pop(index, None)
        self._opens.pop(index, None)

    def retract_to_mark(self, note: str | None = None) -> None:
        """Take back everything drawn since the last flush, and redraw.

        TECHNICAL_DEBT 25, batch 113. A model call that fails mid-answer
        can now be tried again, and the reader must not be shown the
        answer twice -- so what the failed attempt drew is deleted from
        `_entries` and the transcript is redrawn from what is left. The
        redraw is batch 112's `_replay()`, which is the whole reason this
        costs a dozen lines rather than a batch of its own.

        A MARK AND NOT A SPAN, which is the part worth reading. The
        obvious rule is "drop the open span", and it is wrong: interleaved
        reasoning makes `_write_thinking_chunk` close an open ANSWER
        before it draws, so one attempt can leave several entries behind
        with only the last of them open. Measured -- text, then reasoning,
        then text, inside one attempt, is three entries and one open span.
        Dropping the open one would leave the first two on screen and the
        retry would then draw them again underneath.

        THE MARK IS ARMED BY THE FIRST DELTA and CLEARED BY A FLUSH, and
        the asymmetry is the correction of a rule this batch tried first.
        Taking the mark at the flush reads well and is wrong, because
        `write_system`, `write_user`, `write_error` and `write_role` all
        OPEN with `flush_stream()`: a line written while a span was live
        moved the mark past the attempt's own text, so the retraction
        deleted the unrelated line and kept the half-answer. Wrong in
        both directions at once, and found by the test written to pin
        what the rule was supposed to cost.

        Armed at the span's start instead, the ordinary case is identical
        -- the app flushes before a tool line and at the end of a turn,
        so the mark lands at the beginning of the call now streaming --
        and the awkward one degrades to doing nothing, which is the right
        way for it to fail.

        Idempotent, and a no-op when nothing is armed: an attempt that
        failed before its first delta has nothing to take back, which is
        also why the loop guards the event on `shown`. The `note` is
        still written in that case, because the retry is happening
        whether or not this widget had anything to undo.

        `note`, when given, is written under the redraw and survives the
        next retraction; the tail of this method says why that costs
        nothing.
        """
        while (self._retract_mark is not None
               and len(self._entries) > self._retract_mark):
            self._drop_last_entry()
        # The buffers as well as the entries: text held back by the commit
        # cap was produced by the attempt being retracted, and leaving it
        # would splice the dead attempt's tail onto the new one's head.
        self._pending = ""
        self._stream_text = ""
        self._stream_open = False
        self._thinking_pending = ""
        self._thinking_text = ""
        self._thinking_open = False
        # Both spans are closed now, so the replay draws every entry
        # closed -- which is correct here and is exactly what `reflow()`
        # must NOT do, the one place the two callers differ.
        self._retract_mark = None
        # §103. What stood here said a retraction needed no scroll restore
        # because the reader is watching the live end. A reader who is
        # FOLLOWING still is, and stays at the bottom; one who scrolled up
        # to read was being taken there by the retry of a call they were
        # not watching. A selection over the retracted rows goes with them
        # (SV2), one above them stays.
        with self.keeping_place():
            self._replay()
        if note:
            # AND IT SURVIVES THE NEXT RETRACTION for free, which is worth
            # a sentence because the first version of this method bought
            # it with a line of code. `write_system` opens with
            # `flush_stream()`, so the note lands with NOTHING armed, and
            # the next delta arms the mark after it. Two failures
            # therefore leave two lines rather than one reading "attempt 3
            # of 3" with nothing saying there had been an attempt 2 --
            # which is the disclosure §21 spent a section on. Under the
            # rule this batch tried first, where a flush SET the mark, the
            # note would have landed inside the next retraction's region
            # and an explicit advance was needed; the mutation pass found
            # that line still here and no longer doing anything.
            self.write_system(note)

    def _scroll_fraction(self) -> tuple:
        """How far down the transcript the reader is, and whether that is
        the bottom. A fraction rather than a row, because the row COUNT
        changes with the width -- an exact restore is not available at any
        price, and a resize is involuntary, so landing back where /theme
        lands (the bottom) would lose a reader's place on a window drag."""
        limit = self.max_scroll_y
        if not limit:
            return 0.0, True
        return self.scroll_y / limit, self.scroll_y >= limit - 1

    def _restore_scroll(self, fraction: float, at_bottom: bool) -> None:
        """`immediate=True` on both, because the default defers the scroll
        to after the next refresh and the reflow is already over by then --
        the same deferral that makes turning `auto_scroll` off necessary."""
        if at_bottom:
            self.scroll_end(animate=False, immediate=True, x_axis=False)
            return
        self.scroll_to(y=round(fraction * self.max_scroll_y),
                       animate=False, immediate=True)

    # -- the reader's place (ROADMAP_v3 §103 SV1, SV4) -----------------------

    @property
    def following(self) -> bool:
        """Whether new output scrolls this pane (§103 SV1).

        True while the reader is at the bottom, false from the moment they
        scroll up, true again when they get back there -- or when anything
        is submitted at the prompt, which calls `follow()` (the owner's
        choice, so what was sent is seen landing). One rule for all four
        panes (SV4), because they are this widget.
        """
        return self._following

    def follow(self) -> None:
        """Follow new output again, from the bottom (SV1)."""
        self._following = True
        self._unseen = 0
        self._show_marker()
        self._schedule_end()

    def _at_bottom(self) -> bool:
        return round(self.scroll_y) >= self.max_scroll_y

    def watch_scroll_y(self, old_value: float, new_value: float) -> None:
        """Every scroll decides whether the pane follows.

        ONE place reads the position, so a wheel, a scrollbar drag and a
        key all count and nothing has to know which moved it. The write
        path never moves `scroll_y` itself -- it appends rows and queues
        `_end_if_following` -- so a change seen here is a scroll, not a
        write. Nor is a redraw one: `clear()` and the refill happen in one
        call, and the position is clamped only at the next refresh, by when
        the rows are back. Measured: a reader at row 30 was at row 30 after
        a `clear()` and sixty rows drawn again, and this never ran.
        """
        super().watch_scroll_y(old_value, new_value)
        self._sync_follow()

    def _sync_follow(self) -> None:
        self._following = self._at_bottom()
        if self._following:
            self._unseen = 0
        self._show_marker()

    def _schedule_end(self) -> None:
        """Scroll to the end after the next refresh, if still following.

        DECIDED WHEN IT RUNS, not when it is asked for, which is the one
        difference from RichLog's own `scroll_end(immediate=False)`: a
        reader who scrolls up between a write and its deferred scroll would
        otherwise be taken back by a scroll queued before they moved. One
        queued at a time, because a streamed answer writes many rows a
        frame.
        """
        if self._end_pending:
            return
        self._end_pending = True
        self.call_after_refresh(self._end_if_following)

    def _end_if_following(self) -> None:
        self._end_pending = False
        if self._following:
            self.scroll_end(animate=False, immediate=True, x_axis=False)

    def _after_write(self, added: int) -> None:
        if self._following:
            self._schedule_end()
        elif added > 0 and not self._redrawing:
            self._unseen += added
            self._show_marker()

    def _show_marker(self) -> None:
        """Say how much new output is below a reader who scrolled up.

        Capped by the rows actually below the view, because a retraction
        can take back rows that were counted and a reflow re-wraps them.
        """
        count = 0
        if not self._following:
            below = max(0, self.max_scroll_y - round(self.scroll_y))
            count = min(self._unseen, below)
        note = new_lines_marker(count)
        if self.border_subtitle != note:
            self.border_subtitle = note

    @contextmanager
    def keeping_place(self):
        """Redraw inside this and a reader who scrolled up stays put (SV4).

        For the redraws that EMPTY the pane and fill it again: a viewer's
        poll repainting a live run or session, a retraction, a /theme
        replay. Outside this a `reset()` is a NEW pane, which follows, so
        the refill queued a scroll to the end -- measured, a reader scrolled
        up in a live run's viewer was taken to the bottom every time the run
        wrote, because the poll repaints the whole pane. Inside it the
        reset is a repaint and the follow flag carries over.

        The ROW needs no restoring, and an explicit restore here was removed
        when the mutation pass showed nothing could tell it was there: the
        refill happens in the same call as the `clear()`, and the position
        is clamped only at the next refresh (see `watch_scroll_y`). These
        redraws keep the width, so the rows above any change are drawn
        again where they were; `reflow()` changes the width and keeps a
        fraction instead.

        Rows the redraw added count as new output for the marker, and rows
        it took away are taken off the count (a retraction draws less than
        was there, and what it removed is the newest output). A
        selection survives if every row it covers is drawn again unchanged
        (SV2), which is what lets a reader select in a viewer that is still
        being written to.
        """
        following, unseen = self._following, self._unseen
        rows = len(self.lines)
        held = self._held_selection()
        self._redrawing += 1
        try:
            yield self
        finally:
            self._redrawing -= 1
            if following:
                self.follow()
            else:
                # Read back from the position rather than assumed: a redraw
                # that drew less than was there (a retraction) can leave the
                # reader's row at or past the new bottom, and that reader is
                # at the bottom now. NOT done when following, where the end
                # scroll is still queued and the position is stale.
                self._unseen = max(0, unseen + len(self.lines) - rows)
                self._sync_follow()
            self._settle_selection(held)

    # -- selection (ROADMAP_v3 §103 SV2) -------------------------------------
    #
    # Textual has selected text at the SCREEN level since 2.0.0, and the
    # 8.2.8 pin has it; what it needs from a widget is the three methods
    # below, and `RichLog` implements none of them. That is why a drag over
    # the transcript selected nothing, and why `/copy` was the only way out
    # (§26). ctrl+c copies a selection under the rule it already had --
    # "copies when there is something to copy, and starts a quit when there
    # is not" -- see `VenastineApp._copy_selection`.

    def render_line(self, y: int) -> Strip:
        """RichLog's row, with the selection drawn on it and the offsets the
        screen maps a pointer through.

        The OFFSETS are the half RichLog lacks and textual's own `Log` has:
        the screen reads each cell's `offset` metadata to learn which
        character of which row the pointer is over, and a strip without it
        maps nowhere. Applied to RichLog's cached strip before its base
        style, so the strip's own offset cache is hit on every repaint of a
        row that did not change.

        A row past the end of the content carries no offsets, as in `Log`.
        The screen reads a release there as past the content and selects to
        its end by itself; a mapping of those rows to the end of the last
        row was written first, and removed when the mutation pass showed the
        drag into the space below selected the same text without it.
        """
        scroll_x, scroll_y = self.scroll_offset
        row = scroll_y + y
        width = self.scrollable_content_region.width
        line = self._render_line(row, scroll_x, width)
        if row < len(self.lines):
            selection = self._own_selection()
            span = selection.get_span(row) if selection is not None else None
            if span is not None:
                style = self.screen.get_component_rich_style("screen--selection")
                line = _highlight_span(self.lines[row], *span, style).crop_extend(
                    scroll_x, scroll_x + width, self.rich_style)
            line = line.apply_offsets(scroll_x, row)
        return line.apply_style(self.rich_style)

    def get_selection(self, selection):
        """The selected text AS DRAWN (SV2, the owner's choice).

        What is highlighted is what is copied, the way a terminal's own
        selection works: a paragraph keeps the breaks it was wrapped at,
        and labels, a table's borders and a code block's lines come with
        it. Trailing padding is trimmed from every row. The source text of
        whole entries is `/copy`'s job, which this does not replace.
        """
        start = selection.start
        if start is not None and start.y >= len(self.lines):
            return None
        text = "\n".join(strip.text.rstrip() for strip in self.lines)
        return selection.extract(text), "\n"

    def _own_selection(self):
        try:
            return self.screen.selections.get(self)
        except NoScreen:
            return None

    def _drop_selection(self) -> None:
        try:
            screen = self.screen
        except NoScreen:
            return
        if self in screen.selections:
            screen.selections = {widget: selection for widget, selection
                                 in screen.selections.items()
                                 if widget is not self}

    def _held_selection(self):
        """This pane's selection and the text of the rows it covers, or None."""
        selection = self._own_selection()
        if selection is None:
            return None
        return selection, self._rows_under(selection)

    def _rows_under(self, selection) -> list:
        start, end = selection
        first = 0 if start is None else start.y
        last = len(self.lines) - 1 if end is None else end.y
        return [strip.text for strip in self.lines[first:last + 1]]

    def _settle_selection(self, held) -> None:
        """After a redraw: keep the selection if its rows are unchanged.

        One rule for every redraw rather than one per caller. A retraction
        clears a selection over the rows it took back and keeps one above
        them (the proposal's rule); a viewer's repaint keeps it, because a
        live run only appends; a reflow clears it, because a new width
        re-wraps every row.
        """
        if held is None or self._own_selection() is None:
            return
        selection, before = held
        if self._rows_under(selection) != before:
            self._drop_selection()

    def last_answer(self) -> str:
        """The most recent answer in this session, or "" (for /copy last).

        DERIVED, not tracked. `_last_response` used to shadow this list
        from the app, fed by whichever flush site happened to keep
        flush_stream()'s return value -- and the one that mattered did
        not: on_loop_event_message flushes at the terminal `final_response`
        event and discards, so the flush in on_turn_finished found the
        span already closed and returned "" on every streamed turn. The
        field then held whatever had last been assigned by another route
        (a replayed thread's newest answer, a research report) or nothing
        at all, which is what /copy last handed back.

        Every route already writes its answer here -- a streamed span as
        one entry updated in place, a one-shot and a report through
        write_answer, a replay through write_answer per entry -- so
        reading the entry log is the same answer with no second writer to
        keep in step. `reset()` is what clears it, which is the per-thread
        reset §27 AC4 and §43 RM2 already call.

        An empty string when the last answer WAS empty, matching what the
        field did: /copy then says there is nothing to copy rather than
        skipping back to an older answer the session has moved past.
        """
        for role, text in reversed(self._entries):
            if role == "assistant":
                return text
        return ""

    def as_text(self, roles: "frozenset[str] | None" = None) -> str:
        """The session as plain text, for /copy all and /copy conversation.

        `roles` filters the entry log; None keeps everything, which is
        what /copy all wants. A parameter rather than a second method, so
        the label table below stays the only copy -- two renderers of one
        entry log is the shape §22 spent a section removing from the
        trace.
        """
        # `diff` is deliberately absent: the canonical block already
        # opens with the path it describes, so a label would announce
        # the file twice.
        labels = {"user": "you", "assistant": "venastine",
                  "thinking": "thinking"}
        out = []
        for role, text in self._entries:
            if roles is not None and role not in roles:
                continue
            label = labels.get(role)
            out.append(f"{label}: {text}" if label else text)
        return "\n\n".join(out)
