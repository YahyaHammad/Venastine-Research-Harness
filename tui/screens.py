"""
tui/screens.py

ROADMAP_v2 §16 modal screens: the permission prompt (AC2) and the thread
picker (§16 AC1), plus §25's research grant picker.

The permission modal is the load-bearing one. §13 built `permission_channel`
as a plain stdlib queue.Queue precisely so this hand-off works: the worker
thread running _run() blocks on channel.get() while the UI thread shows the
modal, and the user's answer unblocks it. Nothing here is async-aware --
the blocking side is a thread, not a coroutine.

EVERY RENDERABLE BUILT FROM A NON-LITERAL IS WRAPPED IN `Text(...)`
(batch 42, RA1). Textual parses a `str` as MARKUP, so a square bracket
in a tool argument, a claim, a thread preview or an `ask_user` option
is a tag here -- and these screens exist to show a person exactly what
a model asked for. It was Rich's console markup until the textual pin
moved and is Textual's own grammar now; nothing below changed with it,
which is the point of re-measuring rather than assuming. Two live
failures:

  * `sed -i "s/[/]//" f.txt` in a permission payload
    raised MarkupError inside compose(). The screen was pushed and
    never rendered, so its dismissal callback never fired and the
    worker parked on Queue.get() for ATTENDED_APPROVAL_TIMEOUT_S --
    600s, presenting as a hang. ARCHITECTURE.md records that every
    DISMISSAL path must produce a boolean; this is the case that rule
    misses, because a screen that cannot render never reaches one.

  * `ReviewScreen`'s title read `[{severity}]`, and `[high]` is a tag.
    The severity was silently absent from every review modal since
    §20 -- an unconditional defect, needing no adversary at all.

`markup=False` WORKS NOW AND IS STILL NOT THE FIX, which is a
different sentence from the one that stood here. On textual 1.0.0 the
flag was stored by `__init__` and never read by the `visual`
property, so `Static(x, markup=False)` raised anyway -- measured then.
Since the pin moved it is honoured: `visualize(self, content,
markup=self._render_markup)`, and all four payloads below render
literally -- measured again.

The wrap stays, for two reasons that outlived the version fact. It
covers `Selection` and `Button`, which take no such flag and both
parse what they are given. And it is one rule for one file, where the
flag would be a per-constructor argument somebody adding the next
screen has to remember -- which is exactly the failure RA1 is.

What a bare `str` still does on 8.2.8, measured:
  `sed -i "s/[/]//" f.txt` raises, `[bold]x` renders as `x`,
  `[HIGH] rated` renders as ` rated`, and `[1, 2]` survives intact.
That last one is why the rule cannot be a scan for brackets: the
shapes that fail are not the ones a reader expects to be dangerous.

A literal written in THIS file is left alone: it is ours and it is
reviewed. The rule is mechanical, so it holds for the next screen
somebody adds -- test_tui.py walks this file's AST and asserts it.

AND THROUGH A `Shown`, NOT A BARE `Text` (ROADMAP_v3 §145, batch 333).
Textual removes only BEL, BS, VT, FF and CR from what it draws and writes
every other control character to the terminal, so `Text(x)` stopped markup
and nothing else: a conceal sequence in a command hid its end on the
permission modal's pinned headline (measured), and a cursor move or an
OSC 52 clipboard write would reach the terminal from any modal. Each screen
makes one `Shown` per compose and builds every non-literal renderable
through it, which removes the sequences, counts them, and returns `Text`,
so RA1 holds through it. The permission modal's also reveals invisible
characters, batch 160's rule for an approval. A modal where a person
decides puts `Shown.warnings()` above its buttons (TM2). The AST test now
asks for a `Shown` where it asked for `Text`.
"""

import json

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import (
    Button,
    Checkbox,
    Input,
    Label,
    ListItem,
    ListView,
    SelectionList,
    Static,
    TextArea,
)
from textual.widgets.selection_list import Selection

import ssh_targets
from core import ansi
from core.claims_view import claims_header, render_claims
from core.replay import thread_row


class Shown:
    """Text from outside this file, as a modal may draw it, and what that
    cost (ROADMAP_v3 §145, TM1).

    Every terminal control sequence is removed, by the CLI's own
    `ansi.for_display_counted`. With `reveal` -- the permission modal's,
    batch 160's owner ruling that only an approval reveals -- invisible and
    reordering characters are shown as `<U+...>` as well. Returns `Text`, so
    RA1's markup rule holds through it.

    ONE PER COMPOSE, because the count belongs to the question being asked
    and a recomposed screen asks it again: `warnings` is what a modal where
    a person decides shows above its buttons, in the CLI's words (TM2).
    """

    def __init__(self, reveal: bool = False) -> None:
        self.controls = 0
        self.revealed = 0
        self._reveal = reveal

    def __call__(self, value) -> Text:
        clean, removed = ansi.for_display_counted(
            "" if value is None else value)
        self.controls += removed
        if self._reveal:
            clean, shown = ansi.reveal_invisible_counted(clean)
            self.revealed += shown
        return Text(clean)

    def warnings(self) -> list:
        """`[Static]` saying what was removed and revealed, or `[]`."""
        lines = [line for line in (
            ansi.controls_removed_line(self.controls),
            ansi.characters_revealed_line(self.revealed)) if line]
        if not lines:
            return []
        return [Static(Text("\n".join(f"\N{WARNING SIGN} {line}"
                                      for line in lines)),
                       id="modal-cleaned")]


class ScrollBox(VerticalScroll):
    """A bounded block of text whose overflow can actually be reached
    (§46, EP3).

    Two things were wrong with `Static` + `max-height` + `overflow-y`,
    and only the first is the one that looks wrong:

      * `Static.can_focus` is False on the pinned textual 1.0.0, so the
        scrollbar such a rule produces can only be moved by a mouse.
      * A `Static` NEVER reports content taller than its own box --
        `virtual_size` follows the clamped box, not the text -- so
        `max_scroll_y` was 0 and the hidden rows were not scrolled past,
        they were GONE. Measured: nine lines of payload in a seven-row
        block, `max_scroll_y == 0`, End does nothing. Making the Static
        focusable would have fixed the visible half of that and left the
        truncation exactly where it was.

    So the bound belongs on a real scroll container and the text on an
    auto-height child inside it.

    THE BOUND IS `height: auto` WITH A `max-height`, NOT A DEFINITE
    `height` (batch 49, amending EP3). §46 read the zero it measured as
    "a scrollable container asked for `height: auto` resolves to ZERO"
    and prescribed a definite height. The zero was EP1's `1fr` ROW.
    Measured again with the row `auto`, all three spellings differ and
    only one is right:

        25 lines of payload, grid row `auto`
          height: auto                 box=25, no scroll, BUTTONS OUTSIDE
          height: 9                    box=9, 16 scrollable, BUTTONS OUT
          height: auto; max-height: 9  box=9, 16 scrollable, buttons in
        the same three inside a `1fr` row       box=0, all three

    A definite height bounds what this box DRAWS and not what its parent
    RESERVES, so the row kept growing with the payload and pushed the
    Allow/Deny row past the dialog's own `max-height`, where it was
    clipped away entirely. `auto` with a `max-height` reports the bound
    upward, so the dialog stays inside itself -- and it still shrinks for
    a short payload, which a definite height never did.

    Bindings are `ScrollableContainer`'s minus the horizontal ones:
    there is nothing to scroll sideways, because the text wraps.
    """


def asker_label(asked_by, depth, shown) -> list:
    """`[Label]` naming the run that raised a question, or `[]` (§47).

    ONE SENTENCE FOR THE THREE MODALS THAT CAN BE ASKED FROM INSIDE A RUN.
    §47 gave it to the permission modal alone; batch 75's review found the
    sign-off and the model's own question without it, which is where it
    matters most now that three children of one turn can each be asking:
    three sign-off screens naming the grandchild and nothing about who
    asked are three identical screens.

    Empty at depth 0, and that is the right SCOPE rather than a gap: the
    asking run is then the conversation you are looking at, which needs no
    label.

    Returned as a LIST so a caller splices it into its widget list without
    a branch, which is what keeps the placement rule (directly under the
    title, above anything the agent wrote) in one shape across the three.

    Through the screen's `shown` for RA1's reason and §145's -- an agent
    name comes from a file whose author is not necessarily this project.
    """
    if not asked_by:
        return []
    return [Label(shown(f"asked by {asked_by} (depth {depth})"),
                  id="permission-asker")]


class PermissionScreen(ModalScreen[bool]):
    """Approve or deny one tool call. Dismisses with the decision.

    The payload is shown FULL and UNREDACTED: the user must see the exact
    path/command/URL they are being asked to authorise, and truncation or
    redaction here would make the consent uninformed (the param_digest
    truncation is for the transcript only). Logs redact via
    logging_setup._RedactingFormatter and safety/policy_enforcement's
    check_output_policy, so the full value never reaches disk unguarded —
    do not add redaction here to "match" the transcript.

    Full and unredacted, and NOT INTERPRETED: the payload goes
    through `Text(...)` so a bracket in a command stays a bracket.
    Showing the exact value is this screen's whole purpose, and
    markup parsing is a way of showing something else -- see the
    module docstring.

    THE RATIONALE IS NOT EVIDENCE (§42, RA6). It is the agent's own
    sentence about its own call, so it is unverifiable by
    construction: an agent that has been steered writes a reassuring
    one, and that is the case this screen exists for. It is labelled
    as a claim and placed BELOW the notice, which the harness
    computed, so nobody reads the harness as vouching for it. What it
    is actually for is longitudinal -- a thread's worth of stated
    reasons, archived beside the calls, is a drift signal no single
    prompt can be.

    THE SUBJECT OF THE QUESTION IS PINNED, OUTSIDE THE SCROLL (§46,
    EP1). RA6 ordered three things -- the harness's notice, the agent's
    claim, the payload -- and the command is none of them: it is what
    all three are ABOUT. Ranked among them it came last, inside the
    payload, which is how a user came to report that the command was
    visible in the transcript and nowhere on the modal asking about it.
    The payload keeps RA6's order intact below; the headline is lifted
    out of the ranking, not moved up it.

    What the investigation actually found is worse than the ordering,
    and it is recorded here because the obvious reading of the report
    was wrong. `#permission-params` sat in a `1fr` grid row inside a
    `height: auto` dialog, and a fractional row in an auto-height
    container resolves to ZERO. Measured against HEAD in a worktree:
    `region.height == 0`, `virtual_size.height == 0`, nine lines of
    content. The notice, the agent's stated reason and the payload were
    not clipped and scrollable -- they were absent, from every
    permission modal this app has ever shown, for every tool. The
    command was merely the part somebody noticed was missing.

    Nothing caught it because every assertion about this screen reads
    the widget's own VISUAL -- the string it was built from, which a
    widget of zero height still reports in full. §46's tests assert on
    the rendered REGION for that reason.

    The headline is DISPLAY ONLY and is also inside `params`, which is
    still rendered whole below it. That duplication is deliberate for
    the reason the rationale's is: this screen shows the payload
    entire, and the pinned copy is a placement, not a substitution. A
    reader comparing the two is doing something useful.
    """

    BINDINGS = [("escape", "deny", "Deny")]

    def __init__(self, tool_name: str, params: dict, notice: str = None,
                 rationale: str = None, headline: str = None,
                 asked_by: str = None, depth: int = 0,
                 warning: bool = False):
        super().__init__()
        self._tool_name = tool_name
        self._params = params
        # ROADMAP_v3 §142 (LE3). The harness judged this call one a person
        # must not approve on reflex -- a file path a link leads out of the
        # workspace, or, under `file_outside_warning`, any path outside it.
        # The title carries the sign, the dialog's border turns from the
        # shared $warning to $error, and the NOTICE moves out of the
        # scrolled payload into a pinned block of its own directly under
        # the title, because it is the sentence that names the real file.
        self._warning = bool(warning)
        # ROADMAP_v2 §47. WHICH run raised this question, when it was
        # not the conversation itself. A subagent's approvals have
        # always surfaced here -- the channel is inherited -- and the
        # modal said only which TOOL was asked for, so "Allow shell?"
        # over a chat turn and over a nested agent two levels down
        # were the same screen.
        #
        # None for a top-level turn, and that is the right scope
        # rather than a gap: the asking run is then the conversation
        # you are looking at, which needs no label. It becomes
        # load-bearing when two questions can be pending at once,
        # which is why it is a prerequisite for §47's last slice
        # rather than a nicety.
        self._asked_by = asked_by
        self._depth = depth
        # §46 (EP2). What this call is asking to DO -- for `shell`, the
        # command. Resolved by the registry from whichever param the
        # tool declared and passed in already a string, for the reason
        # the rationale is: this module imports nothing from the rest
        # of the project. None for every tool that declares no
        # headline, and the pinned block simply does not render.
        self._headline = headline
        # §42 (RA6). The agent's OWN account of why it wants this call,
        # resolved by the registry from whichever param the tool
        # declared. Passed in rather than looked up: this module
        # imports nothing from the rest of the project and that is
        # worth more than saving a parameter.
        self._rationale = rationale
        # Supplied by the tool via ToolSpec.approval_notice, not composed
        # here: what approving authorises is the TOOL's knowledge.
        # spawn_subagent uses it to list the tools the subagent could then
        # run unprompted, which the params alone never say.
        # DISPLAYED FULL above — see class docstring for why this stays
        # unredacted while the transcript's `▸` digest and the log do not.
        self._notice = notice

    def compose(self) -> ComposeResult:
        try:
            rendered = json.dumps(self._params, indent=2, default=str)
        except (TypeError, ValueError):
            rendered = repr(self._params)
        # HARNESS FACT, THEN AGENT CLAIM, THEN EVIDENCE (§42, RA6).
        # The notice is computed -- `classify_command` decided it --
        # so it is read before any reassurance the model wrote. The
        # payload stays last and stays whole; the rationale appears in
        # it as well, and that duplication is the honest cost of
        # surfacing the field without breaking the rule above that
        # this screen shows the payload entire.
        reason = self._rationale or "(none given)"
        rendered = (f"Agent's stated reason (its own words, unverified):\n"
                    f"  {reason}\n\n{rendered}")
        warned = self._warning and bool(self._notice)
        if self._notice and not warned:
            rendered = f"{self._notice}\n\n{rendered}"
        title = (f"⚠ Allow {self._tool_name}?" if self._warning
                 else f"Allow {self._tool_name}?")
        # §145 (TM1, TM3). Revealing as well as removing: this is the
        # screen where a person authorises the bytes.
        shown = Shown(reveal=True)
        widgets = [Label(shown(title), id="permission-title")]
        # DIRECTLY under the title, above the headline and everything the
        # agent wrote: RA6's ordering says a harness fact is read before an
        # agent's claim, and which run is asking is the most harness-y fact
        # on the screen. See `asker_label` for the rest.
        widgets.extend(asker_label(self._asked_by, self._depth, shown))
        if warned:
            # §142 (LE3). Pinned, not scrolled: the payload box is seven
            # rows and a long rationale would push the one sentence that
            # names the real file below its fold.
            widgets.append(Static(shown(self._notice),
                                  id="permission-warning"))
        if self._headline:
            # `shown(...)` is not optional here (batch 42, RA1; §145).
            # This is the most attacker-influenced string on the screen --
            # a model-authored command shown so a person can vet it -- and
            # `Static` renders a `str` through `Text.from_markup`, so
            # `sed -i "s/[/]//" f.txt` would raise MarkupError inside
            # compose(), leaving the screen pushed, unrendered and its
            # dismissal callback never fired; and a conceal sequence in it
            # hid the end of the command (measured, batch 333). test_tui.py
            # walks this file's AST and asserts the wrapping.
            widgets.append(ScrollBox(
                Static(shown(self._headline), id="permission-command"),
                id="permission-command-box"))
        # The id stays on the STATIC and the scroll container is a
        # `-box` sibling, rather than the other way round: a stylesheet
        # wants the bound and the overflow, which belong to the
        # container, while every assertion in test_rationale.py and
        # test_tui.py asks what text was DRAWN, which only the Static
        # can answer. Moving the id outward would make
        # `query_one("#permission-params")` return a container with no
        # `visual` -- and reading that attribute is how batch 42's
        # markup bug was caught.
        widgets.append(ScrollBox(
            Static(shown(rendered), id="permission-params"),
            id="permission-params-box"))
        # §145 (TM2): above the answers, the CLI's place for it.
        widgets.extend(shown.warnings())
        # ONE bar, centred, holding both answers (batch 49). Two
        # Buttons in a two-column Grid sat at the LEFT of their columns,
        # so a 16-wide Deny left ~22 dead columns beside it while Allow
        # was flush against the padding -- the dialog was centred and its
        # contents were not. A Horizontal with `align: center middle`
        # centres the pair as a unit and keeps both answers the same
        # size, which the alternative (each button filling its half) does
        # not: it would make the permissive answer a target half the
        # width of the modal.
        widgets.append(Horizontal(
            Button("Allow", variant="success", id="allow"),
            Button("Deny", variant="error", id="deny"),
            id="permission-buttons"))
        # A Vertical, not a Grid (batch 49). Every child spanned both
        # columns, so the second column only ever held the Deny button --
        # and the `with-headline` class existed solely to carry a ROW
        # COUNT to the stylesheet, because a Grid's `grid-size` is static
        # and this screen composes three children or four. A Vertical
        # does not care how many there are, so the template it guarded
        # against getting wrong is gone rather than documented.
        yield Vertical(*widgets, id="permission-dialog",
                       classes="link-warning" if self._warning else "")

    def on_mount(self) -> None:
        # ENTER DECLINES (batch 49). Focus lands on the first focusable
        # widget otherwise, which is whichever ScrollBox composed first --
        # so Enter did nothing here, and on ConfirmScreen, whose body is a
        # plain Static, it said YES. The convenient action must not be the
        # permissive one; that is already the recorded reason
        # GrantPickerScreen ships every option unticked, and it applies
        # with more force to a key a person presses without looking.
        self.query_one("#deny", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "allow")

    def action_deny(self) -> None:
        # Escape answers with the SAME value the No button produces.
        # Since §23 a dismissal carrying None would be safe anyway --
        # interaction.decode supplies APPROVAL's declining default -- so
        # this is explicitness rather than hang-prevention: one screen
        # should not have two ways to say no.
        self.dismiss(False)


class GrantPickerScreen(ModalScreen[object]):
    """Pick which approval-gated tools a research run may use (§25 R1).

    Dismisses with a set of names, or None to cancel the run entirely --
    the two are different answers. An empty SET means "run with no grants"
    (a legitimate choice: the pipeline just keeps hiding gated tools),
    while None means "I did not mean to start this at all".

    Per-tool rather than one prompt for the whole set, and each row shows
    what the tool says it does, because the harness cannot tell a
    read-only tool from one that writes or sends -- MCP exposes no such
    metadata. The description and the individual choice are the entire
    substance of informed consent here.
    """

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, offered: list):
        super().__init__()
        self._offered = list(offered)

    def compose(self) -> ComposeResult:
        # Every option starts UNSELECTED. A pre-ticked list would make the
        # convenient action the permissive one, and this prompt exists
        # precisely because nobody will be watching afterwards.
        shown = Shown()
        options = [
            Selection(shown(f"{name}  —  {description}" if description
                            else name),
                      name, False)
            for name, description in self._offered
        ]
        yield Vertical(
            Label("Authorise for this run only", id="grant-title"),
            Static(
                "These tools need approval, and nothing can give it during "
                "an unattended run.\nSpace toggles, Enter confirms, Escape "
                "cancels the run. Nothing is saved.",
                id="grant-help"),
            SelectionList(*options, id="grant-list"),
            *shown.warnings(),
            # A bar with one button in it. NO focus call here and none on
            # ProjectKindScreen: neither screen HAS a declining button --
            # escape is the decline on both -- so there is nothing to
            # focus that would make Enter safe, and focusing the
            # affirmative one for consistency would be the exact
            # inversion PermissionScreen.on_mount exists to prevent.
            Horizontal(
                Button("Run with selected", variant="success",
                       id="grant-ok"),
                id="grant-buttons"),
            id="grant-dialog",
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(set(self.query_one("#grant-list", SelectionList).selected))

    def action_cancel(self) -> None:
        self.dismiss(None)


class SubagentSignoffScreen(ModalScreen[object]):
    """Pick which of a subagent's gated tools it may use unprompted
    (ROADMAP_v2 §23 AC1b).

    Modelled on GrantPickerScreen, and dismissing with the same THREE
    answers for the same reason: a set of names grants those, an EMPTY set
    spawns the agent with nothing granted, and None refuses the spawn
    outright. Those are three different intentions and a bool cannot hold
    them -- which is precisely why §18 shipped this all-or-nothing (S1)
    on a boolean channel, and why it could only be built once §23 gave the
    channel a typed answer.

    Every option starts UNSELECTED. A pre-ticked list makes the convenient
    action the permissive one, and the point of this prompt is that
    approving a spawn used to authorise the child's ENTIRE gated set.
    """

    BINDINGS = [("escape", "refuse", "Refuse")]

    def __init__(self, agent: str, candidates: list, asked_by: str = None,
                 depth: int = 0):
        super().__init__()
        self._agent = agent
        self._candidates = list(candidates)
        # §47, extended by batch 75's review. WHICH run wants to spawn
        # this one -- a different agent from `self._agent`, which is the
        # one about to be spawned. It matters more here than on the
        # permission modal: three children of one turn each spawning a
        # grandchild produce three of these screens, and without this they
        # name the grandchild and nothing else, so they are identical.
        self._asked_by = asked_by
        self._depth = depth

    def compose(self) -> ComposeResult:
        shown = Shown()
        if not self._candidates:
            yield Vertical(
                Label(shown(f"Run {self._agent}?"),
                      id="permission-title"),
                *asker_label(self._asked_by, self._depth, shown),
                Static(shown(f"{self._agent} needs no approval-gated "
                             f"tools."),
                       id="permission-params"),
                *shown.warnings(),
                Horizontal(
                    Button("Run", variant="success", id="signoff-none"),
                    Button("Refuse", variant="error", id="signoff-refuse"),
                    id="permission-buttons"),
                id="permission-dialog",
            )
            return
        options = [Selection(shown(name), name, False)
                   for name in self._candidates]
        yield Vertical(
            Label(shown(f"What may {self._agent} use without asking again?"),
                  id="grant-title"),
            # BOTH branches, because either can be reached from inside a
            # run -- the no-candidates one is what a nested spawn of an
            # agent with no gated tools shows.
            *asker_label(self._asked_by, self._depth, shown),
            Static(
                "Space toggles, then choose. Anything left unticked still "
                "prompts you if the subagent tries it.\nRunning with none "
                "selected is fine. Escape refuses the spawn entirely.",
                id="grant-help"),
            SelectionList(*options, id="signoff-list"),
            *shown.warnings(),
            Horizontal(
                Button("Run with selected", variant="success",
                       id="signoff-ok"),
                Button("Refuse the spawn", variant="error",
                       id="signoff-refuse"),
                id="grant-buttons"),
            id="grant-dialog",
        )

    def on_mount(self) -> None:
        # The refusal, on both branches -- see PermissionScreen.on_mount.
        self.query_one("#signoff-refuse", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "signoff-refuse":
            self.dismiss(None)
        elif event.button.id == "signoff-none":
            self.dismiss(set())
        else:
            self.dismiss(
                set(self.query_one("#signoff-list", SelectionList).selected))

    def action_refuse(self) -> None:
        # Escape REFUSES rather than running with nothing granted. The two
        # are different answers, and the one a user reaches for when they
        # did not mean to start this is the refusal.
        self.dismiss(None)


class MemoryPickerScreen(ModalScreen[object]):
    """Tick the durable memories to forget (ROADMAP_v3 §59, UI1).

    `/forget` with no id opens this, so removing a memory no longer means
    reading a uuid out of the transcript and typing it back. Dismisses with
    the set of ticked ids, or None for Escape and Cancel. The caller asks
    for confirmation before anything is deleted (UI4); this screen only
    picks.

    `options` is `(label, id)` pairs, labelled by `memories/tui_commands.py`
    so this screen does not need to know a memory row's shape. Every row
    starts UNTICKED, GrantPickerScreen's rule: the convenient action must
    not be the destructive one.
    """

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, options: list):
        super().__init__()
        self._options = list(options)

    def compose(self) -> ComposeResult:
        # `shown(...)`: a memory is text a model proposed, so it must not
        # be read as Rich markup (RA1's rule for anything this project did
        # not write itself) or carry a control sequence to the terminal
        # (§145).
        shown = Shown()
        rows = [Selection(shown(label), memory_id, False)
                for label, memory_id in self._options]
        yield Vertical(
            Label("Forget which memories?", id="grant-title"),
            Static(
                "Space ticks a memory. Tab to Forget selected and press "
                "Enter; you confirm before anything is deleted.\nEscape "
                "cancels. /forget <id> still removes one by id.",
                id="grant-help"),
            SelectionList(*rows, id="forget-list"),
            *shown.warnings(),
            Horizontal(
                Button("Forget selected", variant="error", id="forget-ok"),
                Button("Cancel", variant="primary", id="forget-cancel"),
                id="grant-buttons"),
            id="grant-dialog",
        )

    def on_mount(self) -> None:
        # The list, so Space works at once. Not a button: Enter on the
        # affirmative one is what PermissionScreen.on_mount guards against,
        # and on the list Enter only ticks.
        self.query_one("#forget-list", SelectionList).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "forget-cancel":
            self.dismiss(None)
            return
        self.dismiss(set(self.query_one("#forget-list", SelectionList).selected))

    def action_cancel(self) -> None:
        self.dismiss(None)


class QuestionScreen(ModalScreen[object]):
    """Ask the user the model's question (§23 slice 2, AC2).

    Dismisses with a dict, or None. THREE answers, and the middle one is
    the one to lose -- the same distinction SubagentSignoffScreen draws:

      None                     nobody answered. Escape, and the app's
                               shutdown release.
      {"defer": True}          "let's talk about it instead". A REAL
                               answer: the user engaged and declined to
                               pick, which tells the model something that
                               closing the modal does not.
      {"options": [...],       what they chose, what they typed, or both.
       "text": "..."}

    Four affordances, all four from the spec. Options are a SelectionList
    when several may be chosen and Buttons when only one may -- a
    single-select SelectionList would let a user tick three and then be
    told only one counted, which is a worse lie than not offering it.

    UNSELECTED and EMPTY to start, like every other picker here. The
    convenient action must not be the one that answers on the user's
    behalf, and this modal exists precisely because the model does not
    know the answer.

    The screen does NOT validate. Whether a returned option was actually
    offered is core.interaction.decode's job, which is why it takes the
    request -- ProjectKindScreen made the same move for the same reason.
    """

    BINDINGS = [("escape", "dismiss_unanswered", "No answer")]

    def __init__(self, question: str, options=(), multi_select: bool = False,
                 allow_text: bool = True, asked_by: str = None,
                 depth: int = 0):
        super().__init__()
        self._question = question
        self._options = list(options)
        self._multi = bool(multi_select)
        self._allow_text = bool(allow_text)
        # §47, added by batch 75's review. "The assistant has a question"
        # is the right title for a chat turn and an understatement for a
        # subagent two levels down, whose question surfaces on the parent's
        # screen exactly as its approvals do.
        self._asked_by = asked_by
        self._depth = depth

    def compose(self) -> ComposeResult:
        # The question is the MODEL's, so its length is the one thing
        # this screen does not choose -- bounded and scrollable for the
        # same reason the payload block is.
        shown = Shown()
        widgets = [Label("The assistant has a question", id="question-title"),
                   *asker_label(self._asked_by, self._depth, shown),
                   ScrollBox(Static(shown(self._question), id="question-body"),
                             id="question-body-box")]

        if self._options and self._multi:
            widgets.append(Static(
                "Space toggles; several may be chosen.", id="question-help"))
            widgets.append(SelectionList(
                *[Selection(shown(o), o, False) for o in self._options],
                id="question-list"))
            widgets.append(
                Button("Answer", variant="success", id="question-ok"))
        elif self._options:
            # Bounded and scrollable, like the multi-select branch's
            # SelectionList beside it (batch 49). Unbounded, four options
            # of two lines each cost 16 of the dialog's 18 rows and took
            # the Answer button and Discuss instead off the bottom with
            # them. The Buttons are also FIXED WIDTH in the stylesheet:
            # at `width: auto` an option wider than the dialog was
            # CLIPPED, and the same label at `width: 100%` wraps to two
            # centred lines instead.
            #
            # `shown(option)` for batch 42's reason (RA1), which had
            # not reached a Button: these are the MODEL's words, and
            # measured on both the old pin and the new one, a
            # `Button` given a `str` sends it through markup parsing
            # and raises on an unbalanced tag -- inside compose(), so
            # the screen is pushed and never drawn. The multi-select
            # branch above already wraps its `Selection`; this branch
            # simply had not.
            widgets.append(ScrollBox(
                *[Button(shown(option), variant="primary",
                         id=f"question-opt-{index}")
                  for index, option in enumerate(self._options)],
                id="question-options"))

        if self._allow_text:
            widgets.append(Input(
                placeholder="…or write your own answer",
                id="question-text"))
            if not (self._options and self._multi):
                # A submit button for the typed answer. The multi-select
                # branch already has one, and the single-select branch's
                # option Buttons read the Input too -- but an open question
                # with no options at all would otherwise have no way to
                # submit anything.
                widgets.append(
                    Button("Answer", variant="success", id="question-ok"))

        # Always last, always available: the spec's escape is an answer the
        # user can give on purpose, not only a thing that happens when they
        # close the window. In the bar rather than beside it, so it cannot
        # be the child that falls off the bottom -- which is exactly what
        # it was.
        trailing = [w for w in widgets if getattr(w, "id", "") == "question-ok"]
        for widget in trailing:
            widgets.remove(widget)
        widgets.extend(shown.warnings())
        widgets.append(Horizontal(
            *trailing,
            Button("Discuss instead", variant="default", id="question-defer"),
            id="question-buttons"))
        yield Vertical(*widgets, id="question-dialog")

    def on_mount(self) -> None:
        # The first OPTION, which is where focus landed before the options
        # gained a ScrollBox around them -- a scroll container is focusable
        # and would otherwise take it. NOT the declining button: this
        # screen authorises nothing, so there is no permissive answer for
        # Enter to give, and the whole point of it is that the model does
        # not know which option is right.
        for candidate in ("#question-opt-0", "#question-list",
                          "#question-text", "#question-defer"):
            found = self.query(candidate)
            if found:
                found.first().focus()
                return

    def _typed(self) -> str:
        if not self._allow_text:
            return ""
        # Read on EVERY path, like ReviewScreen's note: a user who ticks an
        # option and qualifies it in the box has given one answer, and
        # dropping half of it because they pressed the wrong button first
        # would be silent.
        try:
            return self.query_one("#question-text", Input).value.strip()
        except Exception:  # noqa: BLE001 -- absent when allow_text is False
            return ""

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id or ""
        if button_id == "question-defer":
            self.dismiss({"defer": True})
            return

        chosen = []
        if button_id.startswith("question-opt-"):
            index = int(button_id.rsplit("-", 1)[1])
            chosen = [self._options[index]]
        self._answer(chosen)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        # Enter in the text box answers (batch 49). Textual posts this and
        # nothing handled it, so the one affordance whose entire purpose
        # is being typed into had no way to send what was typed -- and the
        # Answer button it needed instead was the child clipped off the
        # bottom. Through `_answer`, not a second dismissal: one shape of
        # answer, one place that builds it.
        self._answer([])

    def _answer(self, chosen: list) -> None:
        if self._options and self._multi:
            chosen = list(
                self.query_one("#question-list", SelectionList).selected)
        self.dismiss({"options": chosen, "text": self._typed()})

    def action_dismiss_unanswered(self) -> None:
        # None, NOT a deferral. Escape means "I am not dealing with this";
        # "Discuss instead" means "I want to talk about it". The tool says
        # different things to the model about each, so collapsing them here
        # would make the button pointless.
        self.dismiss(None)


class ReviewScreen(ModalScreen[object]):
    """Decide one proposed correction to a finished research run (§20 V4).

    Dismisses with a (decision, notes) tuple. Every dismissal path carries
    one -- escape, the buttons, and the app's shutdown release -- because
    the /research worker is blocked on a queue that must receive AN
    answer. What the answer is matters less than that it arrives:
    interaction.decode turns anything unusable (None, a bare False from
    shutdown, malformed junk) into REVIEW's declining default, so a new
    path added later fails safe -- an edit is never applied because
    nobody answered.

    Four outcomes, not two. Reject and refine are different answers: "this
    is wrong" ends the finding, while "you missed something" sends it back
    with a note. And "reject the rest" is the escape a long review needs,
    safe by construction because it only ever declines -- the affordance
    that must NOT exist is the one that accepts in bulk.
    """

    BINDINGS = [("escape", "reject", "Reject")]

    def __init__(self, finding: dict, round_index: int = 0,
                 max_rounds: int = 0):
        super().__init__()
        self._finding = finding
        self._round = round_index
        self._max_rounds = max_rounds

    def compose(self) -> ComposeResult:
        kind = self._finding.get("kind", "?")
        target = self._finding.get("claim_id") or "the report"
        severity = self._finding.get("severity", "unknown")
        body = (
            f"Why: {self._finding.get('reason', '(no reason given)')}\n\n"
            f"Proposed: {self._finding.get('proposed')}"
        )
        if self._round:
            body = (f"(refinement {self._round} of {self._max_rounds})\n\n"
                    f"{body}")
        shown = Shown()
        yield Vertical(
            # `[{severity}]` is a MARKUP TAG to Rich, so this title
            # rendered WITHOUT its severity on every review modal from
            # §20 until batch 42 -- `[high]` parsed as an unknown
            # style over a zero-width span. The brackets are wanted
            # here; the parsing never was.
            Label(shown(f"{kind} correction to {target}  [{severity}]"),
                  id="review-title"),
            ScrollBox(Static(shown(body), id="review-body"),
                      id="review-body-box"),
            Input(placeholder="Note for the reviewer (used by Refine)",
                  id="review-note"),
            *shown.warnings(),
            # FOUR buttons in ONE row (batch 49). Stacked they cost 12 of
            # the 18 rows a dialog has on an 80x24 terminal, so the body
            # and the note pushed three of the four decisions off the
            # bottom -- Refine, Reject and Reject the rest, which is to
            # say every answer except Accept. Measured at 65 columns of
            # buttons in 70, so they fit the floor as a row.
            Horizontal(
                Button("Accept", variant="success", id="review-accept"),
                Button("Refine", variant="primary", id="review-refine"),
                Button("Reject", variant="error", id="review-reject"),
                Button("Reject the rest", variant="error",
                       id="review-reject-all"),
                id="review-buttons"),
            id="review-dialog",
        )

    def on_mount(self) -> None:
        # The declining answer, like every other consent surface here --
        # see PermissionScreen.on_mount. `reject` and not `reject_all`:
        # both decline, and only one of them declines everything else too.
        self.query_one("#review-reject", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        decisions = {
            "review-accept": "accept",
            "review-refine": "refine",
            "review-reject": "reject",
            "review-reject-all": "reject_all",
        }
        note = self.query_one("#review-note", Input).value.strip()
        self.dismiss((decisions[event.button.id], note))

    def action_reject(self) -> None:
        # Escape declines rather than dismissing with no value, for the
        # same reason PermissionScreen's escape denies.
        self.dismiss(("reject", ""))


class ClaimsScreen(ModalScreen[None]):
    """Every claim a research run produced, with the metadata that decided
    its tier (ROADMAP_v2 §26).

    The report a run ends with is a synthesis. What it was synthesised
    FROM -- which assertions were extracted, which were grounded and by
    how many sources, which carried unexamined assumptions, which were
    revised and how often, and what arithmetic produced each tier -- all
    exists on every Claim and reaches /output/<run_id>/, and none of it was
    reachable from either shell. So a run could be read only as prose,
    with the confidence machinery that is the point of the pipeline
    visible nowhere.

    A MODAL rather than transcript rows: a dozen claims at this detail is
    longer than the report, and dumping it inline would push the answer
    off screen at the moment it arrives. Scrollable, escape closes.

    Takes plain DICTS, not Claim objects, and that is deliberate -- the
    three sources are `vars(c)` for a finished in-session run,
    pipeline_storage.load_pipeline_run() for an earlier one (which already
    returns the dicts vars(c) wrote), and the partial picture assembled
    from PipelineEvents while a run is still going. One shape here means
    no branch inside the renderer, and it is the shape §5 already
    persists.
    """

    BINDINGS = [("escape", "close", "Close")]

    def __init__(self, claims: list, title: str = "Claims",
                 partial: bool = False):
        super().__init__()
        self._claims = list(claims or [])
        self._title = title
        self._partial = partial

    def compose(self) -> ComposeResult:
        # core/claims_view.py says what the view shows (§89), so the
        # CLI's /claims and this screen cannot disagree about a run.
        header = claims_header(self._title, len(self._claims),
                               self._partial)
        # §145 (TM2): stripped and SILENT -- nothing is decided here.
        shown = Shown()
        yield Vertical(
            Label(shown(header), id="claims-title"),
            # A ScrollBox, not a `max-height` Static (batch 49). EP3's
            # second rule was right about this one: a Static's
            # virtual_size follows its clamped box, so a run with more
            # claims than fit had the remainder GONE rather than below
            # the fold, on the one screen whose entire purpose is showing
            # all of them.
            ScrollBox(Static(shown(render_claims(self._claims)),
                             id="claims-body"),
                      id="claims-body-box"),
            id="claims-dialog",
        )

    def action_close(self) -> None:
        self.dismiss(None)


class ConfirmScreen(ModalScreen[bool]):
    """A titled yes/no over a block of text (ROADMAP_v2 §24).

    PermissionScreen is the wrong shape here even though it also returns a
    bool: it titles itself "Allow <tool>?" and renders params as JSON,
    because it exists to gate ONE tool call. /init's question is about a
    set of files, and the substance is the diff -- so the body is text the
    caller composed and the title says what is being decided.

    Escape declines rather than dismissing with no value. Fifth place that
    invariant applies, and here the unsafe failure is a worker parked on a
    queue nobody will answer.
    """

    BINDINGS = [("escape", "decline", "No")]

    def __init__(self, title: str, body: str, confirm_label: str = "Yes"):
        super().__init__()
        self._title = title
        self._body = body
        self._confirm_label = confirm_label

    def compose(self) -> ComposeResult:
        shown = Shown()
        # Before the warning is counted, since it is drawn below it.
        confirm = shown(self._confirm_label)
        yield Vertical(
            Label(shown(self._title), id="permission-title"),
            # The body is a DIFF (/init's file list), so it is the one
            # here most able to outgrow the dialog -- 30 files measured at
            # 36 rows of content in a 16-row box, which took both buttons
            # off the bottom with it. Bounded and scrollable like the
            # payload block, for the same reason.
            ScrollBox(Static(shown(self._body), id="permission-params"),
                      id="permission-params-box"),
            *shown.warnings(),
            Horizontal(
                Button(confirm, variant="success",
                       id="allow"),
                Button("No", variant="error", id="deny"),
                id="permission-buttons"),
            id="permission-dialog",
        )

    def on_mount(self) -> None:
        # See PermissionScreen.on_mount. This screen is where Enter
        # actually said yes: its body was a plain Static, so the
        # affirmative button was the first focusable widget on it.
        self.query_one("#deny", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "allow")

    def action_decline(self) -> None:
        self.dismiss(False)


class NoticeScreen(ModalScreen[None]):
    """Something to read and acknowledge, with one button (ROADMAP_v3 §83,
    CG8).

    OpenAI's guidelines for Sign in with ChatGPT ask for a notice the first
    time someone signs in with plan usage on: that eligible requests use
    their ChatGPT plan and that usage is managed in ChatGPT's settings,
    titled "You're using your ChatGPT plan", with "Got it". There is no
    decision in it, so it is not a ConfirmScreen with the No hidden: Enter,
    Escape and the button all mean the one thing it can mean.
    """

    BINDINGS = [("escape", "acknowledge", "Got it")]

    def __init__(self, title: str, body: str, button_label: str = "Got it"):
        super().__init__()
        self._title = title
        self._body = body
        self._button_label = button_label

    def compose(self) -> ComposeResult:
        # §145 (TM2): stripped and SILENT -- nothing is decided here.
        shown = Shown()
        yield Vertical(
            Label(shown(self._title), id="permission-title"),
            ScrollBox(Static(shown(self._body), id="permission-params"),
                      id="permission-params-box"),
            Horizontal(
                Button(shown(self._button_label), variant="primary",
                       id="notice-ok"),
                id="permission-buttons"),
            id="permission-dialog",
        )

    def on_mount(self) -> None:
        self.query_one("#notice-ok", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(None)

    def action_acknowledge(self) -> None:
        self.dismiss(None)


class ProjectKindScreen(ModalScreen[object]):
    """Which document set /init scaffolds (§24, I13).

    Dismisses with "software", "research", or None to cancel -- three
    answers, not a bool, because cancelling is not the same as picking the
    other one.

    An established project arrives here with a PROPOSAL and the reason for
    it, so the user is confirming a finding. A blank folder arrives with
    neither: there is nothing to infer from, and a proposal would be a
    guess wearing a finding's clothes.
    """

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, proposal=None, reason: str = "", blank: bool = False):
        super().__init__()
        self._proposal = proposal
        self._reason = reason
        self._blank = blank

    def compose(self) -> ComposeResult:
        if self._blank:
            explanation = ("This folder is empty, so there is nothing to go "
                           "on. Which kind of project is this?")
        elif self._proposal:
            explanation = (f"This looks like a {self._proposal} project — "
                           f"{self._reason}. Change it if that is wrong.")
        else:
            explanation = "Which kind of project is this?"
        shown = Shown()
        yield Vertical(
            Label("Set up documentation for which kind of project?",
                  id="permission-title"),
            ScrollBox(Static(
                shown(
                    f"{explanation}\n\n"
                    "software — ARCHITECTURE, ROADMAP, DEVLOG, "
                    "TECHNICAL_DEBT, DOCUMENTATION_STANDARDS, "
                    "TEST_WRITING, BREAKING_CHANGES\n"
                    "research — RESEARCH_QUESTIONS, METHODOLOGY, "
                    "SOURCES, FINDINGS, LIMITATIONS, EXPERIMENT_LOG, "
                    "OPEN_QUESTIONS, DOCUMENTATION_STANDARDS"),
                id="permission-params"),
                id="permission-params-box"),
            *shown.warnings(),
            Horizontal(
                Button("Software", variant="success", id="kind-software"),
                Button("Research", variant="primary", id="kind-research"),
                id="permission-buttons"),
            id="permission-dialog",
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss("research" if event.button.id == "kind-research"
                     else "software")

    def action_cancel(self) -> None:
        self.dismiss(None)


class AgentPickerScreen(ModalScreen[object]):
    """Pick a run to read. Dismisses with a thread id, or None (§47).

    THE KEYBOARD ROUTE to what the sidebar offers on a click. The
    sidebar is deliberately not focusable -- batch 59 refused a tab
    stop and refused to take the arrow keys the suggestion panel
    uses -- so making its rows clickable made navigation reachable by
    mouse only. A key-bound picker keeps the panel as it is and
    mirrors ctrl+t, which is already this project's answer to
    "choose a thread".

    Only runs that HAVE a thread are listed. A row for one that
    cannot be opened would be a control that does nothing, which is
    the rule the sidebar's unbound rows already follow.
    """

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, runs: list[dict]):
        super().__init__()
        self._runs = runs

    def compose(self) -> ComposeResult:
        shown = Shown()
        items = [
            # Indented by the LINEAGE LEVEL the app read off
            # `widgets.lineage_rows`, which is the walk the sidebar
            # indents by -- not `AgentRow.depth`, which is the spawn
            # bound and parts company with the column wherever a span
            # adds a display level without adding a spawn level.
            # `shown(...)` for RA1's reason: an agent name comes from a
            # file this project did not necessarily write. Finished
            # runs read muted: they open like any other row, so the
            # mark is de-emphasis rather than a warning, and `live`
            # defaults True so a hand-built row renders as running.
            ListItem(
                Label(shown(
                    f"{'  ' * run.get('level', 0)}{run['label']}")),
                classes="" if run.get("live", True) else "finished")
            for run in self._runs
        ]
        children = [Label("Read which run?", id="agent-picker-title")]
        if items:
            children.append(ListView(*items, id="agent-picker-list"))
        else:
            children.append(Static(
                "Nothing is running, and this conversation has not "
                "started yet.", id="agent-picker-empty"))
        children.extend(shown.warnings())
        yield Vertical(*children, id="agent-picker-dialog")

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        index = event.list_view.index
        if index is not None and 0 <= index < len(self._runs):
            self.dismiss(self._runs[index]["thread_id"])
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)


class SessionKillScreen(ModalScreen[object]):
    """Pick a background session to stop. Dismisses with a session id, or
    None to cancel (ROADMAP_v3 §49, SS2).

    ALWAYS A PICKER, including for a single session, and that is a
    decision rather than a simplification. §49's adopted default killed
    outright when exactly one was live and showed this list only for
    several, which made one key mean two things -- and the destructive
    one was the case that needed no confirmation. A one-row list costs a
    keypress and removes the mistyped-ctrl+b case entirely.

    It is also the only thing on screen that says what is running until
    the sidebar panel lands, which is why the rows carry the command and
    not just an id.

    The rows arrive already rendered and already REDACTED: the command
    goes through the same output policy the model's own view of it does,
    because a modal is a display surface like any other and a secret does
    not become safe by being shown to the person who typed it.
    """

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, rows: list[dict]):
        super().__init__()
        self._rows = rows

    def compose(self) -> ComposeResult:
        shown = Shown()
        items = [ListItem(Label(shown(row["label"]))) for row in self._rows]
        children = [Label("Stop which session?", id="session-kill-title")]
        if items:
            children.append(ListView(*items, id="session-kill-list"))
        else:
            children.append(Static("Nothing is running.",
                                   id="session-kill-empty"))
        children.extend(shown.warnings())
        yield Vertical(*children, id="session-kill-dialog")

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        index = event.list_view.index
        if index is not None and 0 <= index < len(self._rows):
            self.dismiss(self._rows[index]["id"])
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)


class ThreadPickerScreen(ModalScreen[object]):
    """Pick a thread to resume. Dismisses with a UUID, or None to cancel.

    Reads storage.list_threads(), which since §27 returns CONVERSATIONS only
    -- a research run creates ~15 threads of machinery and every automatic
    compaction one more, and all of them used to be offered here as things
    to resume.

    A row leads with the thread's first user message (§27), because a list
    of uuids and timestamps was still unusable once it was short: filtering
    made the picker correct, and the preview is what makes it answerable.
    The id stays, since it is what --thread and /resume take.

    `note` carries one line shown under the title when the list is not the
    whole story (#30/#32): the picker caps at PICKER_LIMIT rows, and a cap
    that does not say so reads as "this is everything" (M14's rule). Older
    conversations remain reachable by id via /resume.
    """

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, threads: list[dict], note: str = ""):
        super().__init__()
        self._threads = threads
        self._note = note

    def compose(self) -> ComposeResult:
        shown = Shown()
        items = [ListItem(Label(shown(thread_row(t))))
                 for t in self._threads]
        children = [Label("Resume which thread?", id="thread-title")]
        if self._note:
            children.append(Static(shown(self._note),
                                   id="thread-note"))
        if items:
            children.append(ListView(*items, id="thread-list"))
        else:
            children.append(Static("No saved threads yet.", id="thread-empty"))
        children.extend(shown.warnings())
        yield Vertical(*children, id="thread-dialog")

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        index = event.list_view.index
        if index is not None and 0 <= index < len(self._threads):
            self.dismiss(self._threads[index]["id"])
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)


def resume_run_row(run: dict) -> str:
    """One research run in the resume picker (ROADMAP_v3 §98): the start of
    its id, when it started, what state it is in, where it would resume, and
    its query on the line below -- the query is what a person recognises.
    A run that is still 'running' may be live in another process sharing
    app.db, and nothing in the record can tell, so the row says both."""
    status = ("stopped, or still running elsewhere"
              if run.get("status") == "running" else str(run.get("status")))
    started = run.get("started_at")
    when = (started.strftime("%Y-%m-%d %H:%M")
            if hasattr(started, "strftime") else str(started or ""))
    where = (f"cannot resume: {run['note']}" if run.get("note")
             else f"resumes {run.get('stage')}")
    query = " ".join(str(run.get("user_query") or "").split())
    if len(query) > 70:
        query = query[:69] + "…"
    return f"{str(run.get('id'))[:8]}  {when}  {status}  {where}\n  {query}"


def usage_run_row(run: dict) -> str:
    """One research run in `/usage --run`'s picker (ROADMAP_v3 §108, PW5):
    `resume_run_row`'s first three columns and its query, for any status."""
    status = ("running, or stopped" if run.get("status") == "running"
              else str(run.get("status")))
    started = run.get("started_at")
    when = (started.strftime("%Y-%m-%d %H:%M")
            if hasattr(started, "strftime") else str(started or ""))
    query = " ".join(ansi.for_display(str(run.get("user_query") or "")).split())
    if len(query) > 70:
        query = query[:69] + "…"
    return f"{str(run.get('id'))[:8]}  {when}  {status}\n  {query}"


class _RunPicker:
    """What both research-run pickers share: pick a stored run, dismiss
    with its id, or None to cancel. A mixin rather than a base screen, so
    the modal table in test_tui.py has a row for each screen a person can
    see and none for this.

    The thread picker's shape and its CSS, because it is the same decision
    one level up -- which earlier piece of work to look at again -- and a
    second look for it would be a second thing to keep styled.
    """

    TITLE_TEXT = ""
    EMPTY_TEXT = ""

    def __init__(self, runs: list[dict], note: str = ""):
        super().__init__()
        self._runs = runs
        self._note = note

    def row(self, run: dict) -> str:
        raise NotImplementedError

    def compose(self) -> ComposeResult:
        shown = Shown()
        items = [ListItem(Label(shown(self.row(r)))) for r in self._runs]
        children = [Label(shown(self.TITLE_TEXT), id="thread-title")]
        if self._note:
            children.append(Static(shown(self._note), id="thread-note"))
        if items:
            children.append(ListView(*items, id="thread-list"))
        else:
            children.append(Static(shown(self.EMPTY_TEXT), id="thread-empty"))
        children.extend(shown.warnings())
        yield Vertical(*children, id="thread-dialog")

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        index = event.list_view.index
        if index is not None and 0 <= index < len(self._runs):
            self.dismiss(self._runs[index]["id"])
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)


class ResumeRunPickerScreen(_RunPicker, ModalScreen[object]):
    """Pick a failed, abandoned or scouted research run to resume
    (ROADMAP_v3 §98, §113).

    A run this build cannot resume is still listed, with the reason, so a
    person looking for it learns why rather than wondering where it went;
    choosing it gets the same reason as an error.
    """

    BINDINGS = [("escape", "cancel", "Cancel")]
    TITLE_TEXT = "Resume which research run?"
    EMPTY_TEXT = "No failed, abandoned or scouted research run to resume."

    def row(self, run: dict) -> str:
        return resume_run_row(run)


class UsageRunPickerScreen(_RunPicker, ModalScreen[object]):
    """Pick a stored research run for `/usage --run` (ROADMAP_v3 §108,
    PW5): every status, since a finished run's totals are as worth
    reading as a failed one's."""

    BINDINGS = [("escape", "cancel", "Cancel")]
    TITLE_TEXT = "Show the totals of which research run?"
    EMPTY_TEXT = "No research run stored yet."

    def row(self, run: dict) -> str:
        return usage_run_row(run)


class SecretScreen(ModalScreen[object]):
    """Ask for one secret, masked (ROADMAP_v3 §49 slice 5a, SS59).

    THE FIRST MASKED INPUT IN THIS PROJECT, which is why it is its own
    screen rather than a flag on QuestionScreen. The KIND is what tells a
    shell how to render (§23 AC1), and here the rendering IS the substance: a
    flag that a screen forgot to read would show the passphrase in clear
    while every test about the plumbing still passed.

    Four properties this screen owes, none of which QuestionScreen has:

      * `password=True`, so the characters are never drawn;
      * the value is dismissed and NOTHING ELSE. It is not put in a
        reactive, not logged, not echoed into the transcript, and not kept
        on the screen object past `dismiss` -- `on_button_pressed` reads
        the widget and hands the string straight out;
      * Escape and the Cancel button dismiss with None, which
        `interaction.decode` turns into the declining default. A dismissed
        passphrase prompt must not become an empty passphrase, because an
        empty passphrase is an authentication ATTEMPT (SS59);
      * Enter submits, because a password field that needs a mouse is a
        password field people paste into something else first.
    """

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, title: str, body: str = "",
                 confirm_label: str = "Unlock"):
        super().__init__()
        self._title = title
        self._body = body
        self._confirm_label = confirm_label

    def compose(self) -> ComposeResult:
        # The title and body can carry a prompt an `ssh` or `sudo` on
        # the other end wrote (§145).
        shown = Shown()
        confirm = shown(self._confirm_label)
        widgets = [Label(shown(self._title), id="permission-title")]
        if self._body:
            widgets.append(
                ScrollBox(Static(shown(self._body), id="permission-params"),
                          id="permission-params-box"))
        widgets.append(Input(password=True, id="secret-value"))
        widgets.extend(shown.warnings())
        widgets.append(Horizontal(
            Button(confirm, variant="success",
                   id="secret-ok"),
            Button("Cancel", variant="error", id="secret-cancel"),
            id="permission-buttons"))
        yield Vertical(*widgets, id="permission-dialog")

    def on_mount(self) -> None:
        self.query_one("#secret-value", Input).focus()

    def _submit(self) -> None:
        self.dismiss(self.query_one("#secret-value", Input).value)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "secret-ok":
            self._submit()
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)


class SourcesScreen(ModalScreen[object]):
    """ROADMAP_v3 §113 (WT5). A research run's question about the sources it
    could not read: the list, where to put a file, and three answers.

    Dismisses with {"choice": one of the offered keys, or None, "text":
    what was typed}, or None -- Escape, and the app's shutdown release --
    which core.interaction.decode reads as "proceed without them", the
    answer the run gave before it could ask.

    NO "discuss instead": QuestionScreen's escape is for the model's own
    question, and a research pass has nobody to discuss it with. A typed
    answer with none of the three chosen is a note the next attempt is
    given.
    """

    BINDINGS = [("escape", "dismiss_unanswered", "No answer")]

    def __init__(self, title: str, body: str, choices=(), labels=()):
        super().__init__()
        self._title = title
        self._body = body
        self._choices = list(choices)
        self._labels = list(labels)

    def compose(self) -> ComposeResult:
        # The body names URLs a model asked for, so it is Text, never
        # markup, with no control sequence (§145), and bounded and
        # scrollable: 111 of them is a real list.
        shown = Shown()
        yield Vertical(
            Label(shown(self._title), id="sources-title"),
            ScrollBox(Static(shown(self._body), id="sources-body"),
                      id="sources-body-box"),
            # Compact, one row each: all three answers stay in view beside a
            # list that takes the rest of the dialog.
            Vertical(*[Button(shown(label), variant="primary", compact=True,
                              id=f"sources-opt-{index}")
                       for index, label in enumerate(self._labels)],
                     id="sources-options"),
            Input(placeholder="...or write your own answer (a note for the "
                              "next attempt)", id="sources-text"),
            *shown.warnings(),
            Horizontal(Button("Answer", variant="success", id="sources-ok"),
                       id="sources-buttons"),
            id="sources-dialog")

    def on_mount(self) -> None:
        found = self.query("#sources-opt-0")
        if found:
            found.first().focus()

    def _typed(self) -> str:
        try:
            return self.query_one("#sources-text", Input).value.strip()
        except Exception:  # noqa: BLE001 -- absent only on a torn-down screen
            return ""

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id or ""
        if button_id.startswith("sources-opt-"):
            index = int(button_id.rsplit("-", 1)[1])
            self.dismiss({"choice": self._choices[index],
                          "text": self._typed()})
        elif button_id == "sources-ok":
            self.dismiss({"choice": None, "text": self._typed()})

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if self._typed():
            self.dismiss({"choice": None, "text": self._typed()})

    def action_dismiss_unanswered(self) -> None:
        self.dismiss(None)


#: What a ProviderPickerScreen answers for its last row.
NEW_PROVIDER = object()


class ProviderPickerScreen(ModalScreen[object]):
    """Pick a provider to edit, or make a new one (ROADMAP_v3 §125, PE1).

    Dismisses with a provider's name, NEW_PROVIDER, or None. The rows are
    the app's: `(name, label)`, where the label already says the URL and
    whether a key is held -- never the key itself.
    """

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, rows: list):
        super().__init__()
        self._rows = list(rows)

    def compose(self) -> ComposeResult:
        shown = Shown()
        items = [ListItem(Label(shown(label))) for _name, label in self._rows]
        items.append(ListItem(Label(shown("+ New provider")),
                              classes="new-provider"))
        yield Vertical(
            Label("Edit which provider?", id="provider-picker-title"),
            ListView(*items, id="provider-picker-list"),
            *shown.warnings(),
            id="provider-picker-dialog")

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        index = event.list_view.index
        if index is None:
            self.dismiss(None)
        elif index == len(self._rows):
            self.dismiss(NEW_PROVIDER)
        elif 0 <= index < len(self._rows):
            self.dismiss(self._rows[index][0])
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)


#: The account picker's last row: register another ChatGPT account.
NEW_ACCOUNT = object()


class AccountPickerScreen(ModalScreen[object]):
    """Pick a saved ChatGPT account, or add another (ROADMAP_v3 §137, MA3).

    Dismisses with an account id, NEW_ACCOUNT, or None. The rows are the
    app's: `(account, label)`, where the label says whose it is and whether
    it is signed in or in use in this window -- never a token.
    """

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, rows: list):
        super().__init__()
        self._rows = list(rows)

    def compose(self) -> ComposeResult:
        shown = Shown()
        items = [ListItem(Label(shown(label)))
                 for _account, label in self._rows]
        items.append(ListItem(Label(shown("+ Add another account")),
                              classes="new-account"))
        yield Vertical(
            Label("Use which ChatGPT account?", id="account-picker-title"),
            ListView(*items, id="account-picker-list"),
            *shown.warnings(),
            id="account-picker-dialog")

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        index = event.list_view.index
        if index is None:
            self.dismiss(None)
        elif index == len(self._rows):
            self.dismiss(NEW_ACCOUNT)
        elif 0 <= index < len(self._rows):
            self.dismiss(self._rows[index][0])
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)


#: The flags a provider's form offers, with the words it offers them in.
#: `is_v1_compatible` is not one: it says which wire a provider speaks, a
#: custom name only works on the OpenAI-compatible one, and the three
#: native names are routed by name (core/client.py) -- so it is a fact the
#: form shows by what it asks, never a box to tick.
PROVIDER_FLAGS = (
    ("supports_stream_usage", "Reports token usage while streaming"),
    ("echoes_reasoning", "Send its reasoning back on the next request"),
    ("accepts_images", "Accepts images"),
)


class ProviderFormScreen(ModalScreen[object]):
    """One provider's settings, to save or to delete (ROADMAP_v3 §125, PE2).

    Dismisses with None (cancelled), `{"action": "delete"}`, or
    `{"action": "save", "name", "url", "key", "flags"}`, where `key` is None
    to keep the stored key, `""` to remove it, or the new key; and `url` is
    None when the form did not ask for one.

    THE KEY IS MASKED and handled as SecretScreen handles a secret: read
    from the widget at submit and handed straight out, never put in a
    reactive or a label. An empty field KEEPS the stored key, because a
    form that cleared a key whenever its field was left alone would make
    "change one flag" also mean "lose the key".

    VALIDATION IS THE CALLER'S, passed in as `validate(answer) -> str|None`,
    so the rules stay beside the writes they protect (core/connect.py's
    name and URL rules) while a refusal still keeps the form open with the
    reason under it, rather than closing it and making the person type
    everything again.
    """

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, name=None, entry=None, *, asks_url: bool = True,
                 echoes: bool = True, validate=None):
        super().__init__()
        self._name = name
        self._entry = dict(entry or {})
        self._asks_url = asks_url
        self._echoes = echoes
        self._validate = validate or (lambda answer: None)

    @property
    def is_new(self) -> bool:
        return self._name is None

    def compose(self) -> ComposeResult:
        title = ("New provider (OpenAI-compatible)" if self.is_new
                 else f"Edit {self._name}")
        shown = Shown()
        fields = []
        if self.is_new:
            fields += [Label("Name"),
                       Input(placeholder="MYPROVIDER", id="provider-name",
                             compact=True)]
        if self._asks_url:
            fields += [Label("Base URL"),
                       Input(value=self._entry.get("API_URL", ""),
                             placeholder="https://host/v1", id="provider-url",
                             compact=True)]
        has_key = bool(self._entry.get("API_KEY")
                       or self._entry.get("has_key"))
        if self.is_new:
            key_words = "API key"
        elif has_key:
            key_words = "API key -- leave empty to keep the stored one"
        else:
            key_words = "API key -- none stored"
        fields += [Label(shown(key_words)),
                   Input(password=True, placeholder="optional",
                         id="provider-key", compact=True)]
        if has_key:
            fields.append(Checkbox("Remove the stored key",
                                   id="provider-clear-key", compact=True))
        for flag, words in PROVIDER_FLAGS:
            if flag == "echoes_reasoning" and not self._echoes:
                continue
            fields.append(Checkbox(shown(words), bool(self._entry.get(flag)),
                                   id=f"provider-flag-{flag}", compact=True))
        buttons = [Button("Save", variant="success", id="provider-save")]
        if not self.is_new:
            buttons.append(Button("Delete", variant="error",
                                  id="provider-delete"))
        buttons.append(Button("Cancel", id="provider-cancel"))
        yield Vertical(
            Label(shown(title), id="permission-title"),
            ScrollBox(*fields, id="provider-fields"),
            Static("", id="provider-error"),
            *shown.warnings(),
            Horizontal(*buttons, id="permission-buttons"),
            id="permission-dialog")

    def on_mount(self) -> None:
        first = "#provider-name" if self.is_new else "#provider-key"
        self.query_one(first, Input).focus()

    def _answer(self) -> dict:
        name = (self.query_one("#provider-name", Input).value.strip()
                if self.is_new else self._name)
        url = (self.query_one("#provider-url", Input).value.strip()
               if self._asks_url else None)
        typed = self.query_one("#provider-key", Input).value
        clear = self.query("#provider-clear-key")
        if clear and clear.first(Checkbox).value:
            key = ""
        elif typed.strip():
            key = typed
        else:
            key = None
        flags = {}
        for flag, _words in PROVIDER_FLAGS:
            box = self.query(f"#provider-flag-{flag}")
            if box:
                flags[flag] = bool(box.first(Checkbox).value)
        return {"action": "save", "name": name, "url": url, "key": key,
                "flags": flags}

    def _save(self) -> None:
        answer = self._answer()
        problem = self._validate(answer)
        if problem:
            self.query_one("#provider-error", Static).update(
                Shown()(problem))
            return
        self.dismiss(answer)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._save()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "provider-save":
            self._save()
        elif event.button.id == "provider-delete":
            self.dismiss({"action": "delete"})
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)


#: What an SshPickerScreen answers for its last row.
NEW_SSH_TARGET = object()


class SshPickerScreen(ModalScreen[object]):
    """Pick an SSH target to edit, or make a new one (ROADMAP_v3 §149, ST1).

    ProviderPickerScreen's shape. Dismisses with a target's name,
    NEW_SSH_TARGET, or None. The rows are the app's `(name, label)`, where
    the label says the address, the folder, which secrets the store holds
    and which target is active -- never a secret.
    """

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, rows: list):
        super().__init__()
        self._rows = list(rows)

    def compose(self) -> ComposeResult:
        shown = Shown()
        # Static, not Label: a row names an address, a folder and what is
        # held, and a Label is cut at the dialog's edge where Static wraps.
        items = [ListItem(Static(shown(label))) for _name, label in self._rows]
        items.append(ListItem(Static(shown("+ New target")),
                              classes="new-target"))
        yield Vertical(
            Label("Edit which SSH target?", id="ssh-picker-title"),
            ListView(*items, id="ssh-picker-list"),
            *shown.warnings(),
            id="ssh-picker-dialog")

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        index = event.list_view.index
        if index is None:
            self.dismiss(None)
        elif index == len(self._rows):
            self.dismiss(NEW_SSH_TARGET)
        elif 0 <= index < len(self._rows):
            self.dismiss(self._rows[index][0])
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)


class SshAliasScreen(ModalScreen[object]):
    """Pick an alias of `~/.ssh/config` to fill the SSH form from
    (ROADMAP_v3 §149, ST6, ST29).

    Dismisses with the chosen `ssh_targets.Alias`, or None. A row says
    what `ssh NAME` would connect to; an alias that reaches its host
    through another says so instead, and the form refuses it when picked.
    The names and addresses come from a file nobody here wrote, so they are
    drawn through `Shown`.
    """

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, aliases: list):
        super().__init__()
        self._aliases = list(aliases)

    def compose(self) -> ComposeResult:
        shown = Shown()
        items = [ListItem(Static(shown(f"{alias.name} -- {alias.summary}")))
                 for alias in self._aliases]
        yield Vertical(
            Label("Import which alias from ~/.ssh/config?",
                  id="ssh-alias-title"),
            ListView(*items, id="ssh-alias-list"),
            Static("Copies its HostName, User, Port and IdentityFile into "
                   "the form, to check before you save. Commands still run "
                   "without the file.", id="ssh-alias-note"),
            *shown.warnings(),
            id="ssh-alias-dialog")

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        index = event.list_view.index
        if index is not None and 0 <= index < len(self._aliases):
            self.dismiss(self._aliases[index])
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)


class SshHostKeyScreen(ModalScreen[object]):
    """Confirm one host key for the SSH form to pin (ROADMAP_v3 §149, ST7,
    ST28, ST31, ST33).

    Dismisses with the chosen key's line, or None. Each row is a key's
    type, its SHA256 fingerprint, and the command that prints the same
    fingerprint on the server, which is the check a person makes before
    picking. When something is pinned already and none of these keys is
    it, the screen says so above the list, naming the pinned fingerprint:
    the server's key has changed since, and picking one replaces the pin
    only when the form is saved (ST33).
    """

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, keys: list, *, where: str, pinned: str = ""):
        super().__init__()
        self._keys = list(keys)
        self._where = where
        self._pinned = pinned

    def compose(self) -> ComposeResult:
        shown = Shown()
        held = {(k.kind, k.fingerprint)
                for k in ssh_targets.host_keys(self._pinned)}
        widgets = [Label(shown(f"Pin which host key of {self._where}?"),
                         id="ssh-keys-title")]
        if held and ssh_targets.pinned_among(self._pinned, self._keys) \
                is False:
            pinned = "; ".join(f"{kind} {fingerprint}"
                               for kind, fingerprint in sorted(held))
            widgets.append(Static(
                shown(f"None of these is the key pinned now ({pinned}). The "
                      f"server's key has changed since it was pinned -- a "
                      f"reinstall, or someone in the middle -- so check on "
                      f"the server before you pick one."),
                id="ssh-keys-changed"))
        items = []
        for key in self._keys:
            now = ("  (pinned now)" if (key.kind, key.fingerprint) in held
                   else "")
            items.append(ListItem(Static(shown(
                f"{key.kind}  {key.fingerprint}{now}\n"
                f"  on the server: {key.server_check}"))))
        widgets += [
            ListView(*items, id="ssh-keys-list"),
            Static("Pick the one whose fingerprint the server prints. "
                   "Saving the form pins it.", id="ssh-keys-note"),
            *shown.warnings()]
        yield Vertical(*widgets, id="ssh-keys-dialog")

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        index = event.list_view.index
        if index is not None and 0 <= index < len(self._keys):
            self.dismiss(self._keys[index].line)
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)


#: A target's three secrets (ST4), in `ssh_targets.SECRET_SUFFIXES`' order,
#: with the words the form names them by.
SSH_SECRET_WORDS = (
    ("key_passphrase", "Key passphrase"),
    ("login", "Login password"),
    ("sudo", "sudo password"),
)


class SshFormScreen(ModalScreen[object]):
    """One SSH target's settings and secrets, to save or to delete
    (ROADMAP_v3 §149, ST1, ST3, ST4).

    Dismisses with None (cancelled), `{"action": "delete"}`, or
    `{"action": "save", "use", "name", "host", "user", "port",
    "identity_file", "remote_workspace", "host_key", "secrets",
    "sudo_from_login"}`. `port` is the text typed. `secrets` maps each of
    the three to None to keep what is stored, `""` to remove it, or the new
    value; `sudo_from_login` writes the login password to the sudo entry as
    well (SS58's twin, still two entries). `use` is the "Save and use"
    button (ST8).

    THE SECRETS ARE ProviderFormScreen's KEY: masked, read from the widget
    at submit and handed straight out, never put in a reactive or a label,
    and an empty field KEEPS what is stored. Each one's words say whether the
    store holds it -- from the target's flags (ST13), never from the store,
    so the form opens without the master passphrase, which is asked for
    only when a save has a secret to write (ST19).

    `fields` fills the form: a target being edited, or -- with `error`, the
    sentence drawn under it -- what was typed before a save the store
    refused, secrets left out (ST19). The host key is a box of several lines
    rather than an Input, because Textual's Input keeps only the first line
    of a paste and `ssh-keyscan` prints a comment above its keys.

    WHAT FILLS IT FOR YOU (ST6, ST7). "Import from ~/.ssh/config" picks an
    alias (`SshAliasScreen`) and copies its address into the fields, with
    notes on what was not carried. "Fetch host key" asks the server, in a
    worker thread since it waits on the network, and "Copy from
    ~/.ssh/known_hosts" reads the user's own file; either offers the keys
    found for the person to confirm one (`SshHostKeyScreen`), which goes
    into the box. Nothing is pinned until the form is saved, so Cancel
    still leaves the target as it was.

    VALIDATION IS THE CALLER'S, ProviderFormScreen's reason:
    `validate(answer) -> str|None`, with the refusal shown under the form.
    """

    class KeysFetched(Message):
        """The fetch's answer, posted from its worker thread."""

        def __init__(self, where: str, text: str, problem: str) -> None:
            super().__init__()
            self.where = where
            self.text = text
            self.problem = problem

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, name=None, fields=None, *, stored=(None, None, None),
                 active: bool = False, validate=None, error: str = ""):
        super().__init__()
        self._name = name
        self._fields = dict(fields or {})
        self._stored = tuple(stored)
        self._active = active
        self._validate = validate or (lambda answer: None)
        self._error = error

    @property
    def is_new(self) -> bool:
        return self._name is None

    def _field(self, key: str, default="") -> str:
        value = self._fields.get(key, default)
        return "" if value is None else str(value)

    def compose(self) -> ComposeResult:
        shown = Shown()
        # A field's value is drawn by its Input, which writes a control
        # sequence through as Label does (§145). What is saved is checked
        # for them when it is read, so this is the same cleaning, counted,
        # for a value a later caller fills the form with.
        clean = {key: shown(self._field(key, default)).plain
                 for key, default in (("name", self._name or ""),
                                      ("host", ""), ("user", ""),
                                      ("port", 22), ("identity_file", ""),
                                      ("remote_workspace", ""),
                                      ("host_key", ""))}
        if self.is_new:
            title = "New SSH target"
        else:
            title = f"Edit {self._name}" + (" (active)" if self._active
                                            else "")
        host = clean["host"]
        port = clean["port"]
        # The notes are Static, which wraps; a Label is cut at the dialog's
        # edge, measured at 80 columns.
        fields = [
            Button("Import from ~/.ssh/config", id="ssh-import",
                   compact=True),
            Static("", id="ssh-note"),
            Label("Name"),
            Input(value=clean["name"], placeholder="build-box",
                  id="ssh-name", compact=True),
            Label("Host"),
            Input(value=host, placeholder="host.example.org",
                  id="ssh-host", compact=True),
            Label("User"),
            Input(value=clean["user"], id="ssh-user", compact=True),
            Label("Port"),
            Input(value=port, restrict=r"[0-9]*", max_length=5,
                  id="ssh-port", compact=True),
            Static("Key file -- leave empty to offer ssh's default keys "
                   "(~/.ssh/id_ed25519, id_rsa and the rest) and the agent's"),
            Input(value=clean["identity_file"], placeholder="optional",
                  id="ssh-identity", compact=True),
            Static("Remote folder -- the absolute path every command starts "
                   "in"),
            Input(value=clean["remote_workspace"],
                  placeholder="/home/me/work", id="ssh-folder", compact=True),
            Static(shown(self._key_words(clean["host_key"])),
                   id="ssh-key-words"),
            TextArea(clean["host_key"], soft_wrap=True, compact=True,
                     id="ssh-host-key"),
            Horizontal(Button("Fetch host key", id="ssh-fetch", compact=True),
                       Button("Copy from ~/.ssh/known_hosts",
                              id="ssh-known-hosts", compact=True),
                       id="ssh-key-buttons"),
            Static("Secrets are kept in the encrypted secrets store, under "
                   "the master passphrase, which is asked for when you save "
                   "one."),
        ]
        for (suffix, words), held in zip(SSH_SECRET_WORDS, self._stored):
            dash = suffix.replace("_", "-")
            if held is True:
                state = f"{words} -- stored; leave empty to keep it"
            elif held is None:
                state = (f"{words} -- may be stored (the secrets store is "
                         f"locked); leave empty to keep it")
            else:
                state = f"{words} -- none stored"
            fields += [Static(shown(state)),
                       Input(password=True, placeholder="optional",
                             id=f"ssh-secret-{dash}", compact=True)]
            if held is not False:
                fields.append(Checkbox(shown(f"Remove the stored "
                                             f"{words[0].lower()}{words[1:]}"),
                                       id=f"ssh-clear-{dash}", compact=True))
            if suffix == "sudo":
                fields.append(Checkbox("sudo uses the login password",
                                       id="ssh-sudo-from-login", compact=True))
        buttons = [Button("Save", variant="success", id="ssh-save")]
        if not self._active:
            buttons.append(Button("Save and use", variant="primary",
                                  id="ssh-save-use"))
        if not self.is_new:
            buttons.append(Button("Delete", variant="error", id="ssh-delete"))
        buttons.append(Button("Cancel", id="ssh-cancel"))
        yield Vertical(
            Label(shown(title), id="permission-title"),
            ScrollBox(*fields, id="ssh-fields"),
            Static(shown(self._error), id="ssh-error"),
            *shown.warnings(),
            Horizontal(*buttons, id="permission-buttons",
                       classes="ssh-buttons"),
            id="permission-dialog")

    def on_mount(self) -> None:
        self.query_one("#ssh-note", Static).display = False
        first = "#ssh-name" if self.is_new else "#ssh-host"
        self.query_one(first, Input).focus()

    @staticmethod
    def _key_words(text: str, picked: bool = False) -> str:
        """The words above the host key box: what is in it, and the ways
        to fill it."""
        fingerprints = "; ".join(ssh_targets.host_key_fingerprints(text))
        if picked:
            return f"Host key -- picked: {fingerprints}. Save pins it"
        if fingerprints:
            return (f"Host key -- pinned: {fingerprints}. Fetch or copy it "
                    f"again to replace it, or paste a known_hosts line")
        return ("Host key -- none pinned; commands are refused until one is. "
                "Fetch it, copy it from ~/.ssh/known_hosts, or paste a "
                "known_hosts line")

    def _say(self, words: str) -> None:
        self.query_one("#ssh-error", Static).update(Shown()(words))

    def _address(self) -> tuple:
        """`(host, port, user, problem)` from what is typed now."""
        host, user = self._text("ssh-host"), self._text("ssh-user")
        port_text = self._text("ssh-port") or str(ssh_targets.DEFAULT_PORT)
        if not host:
            return host, 0, user, "Type the host first."
        if not port_text.isdigit() or not 1 <= int(port_text) <= 65535:
            return host, 0, user, "The port is a whole number from 1 to 65535."
        return host, int(port_text), user, ""

    def _import(self) -> None:
        path = ssh_targets.ssh_config_path()
        try:
            aliases = ssh_targets.config_aliases()
        except FileNotFoundError:
            self._say(f"There is no {path} to import from.")
            return
        except OSError as exc:
            self._say(f"{path} could not be read ({exc.strerror or exc}).")
            return
        if not aliases:
            self._say(f"{path} names no host without a wildcard, so there is "
                      f"nothing to import.")
            return
        self.app.push_screen(SshAliasScreen(aliases), self._imported)

    def _imported(self, alias) -> None:
        if alias is None:
            return
        shown = Shown()
        if alias.refusal:
            self._say(f"{alias.name} was not imported: it {alias.refusal}. "
                      f"Nothing was filled in.")
            return
        name = self.query_one("#ssh-name", Input)
        if not name.value.strip():
            name.value = shown(alias.name).plain
        for widget_id, value in (("ssh-host", alias.host),
                                 ("ssh-user", alias.user),
                                 ("ssh-port", str(alias.port)),
                                 ("ssh-identity", alias.identity_file)):
            self.query_one(f"#{widget_id}", Input).value = shown(value).plain
        note = self.query_one("#ssh-note", Static)
        note.update(shown(" ".join(
            (f"Filled in from {alias.name} in ~/.ssh/config; check it "
             f"before you save.",) + alias.notes)))
        note.display = True
        self._say("")

    def _fetch(self) -> None:
        host, port, user, problem = self._address()
        if not problem and not user:
            problem = ("Type the user first: the fetch connects as that user "
                       "and stops before logging in.")
        if problem:
            self._say(problem)
            return
        where = ssh_targets.lookup_name(host, port)
        self.query_one("#ssh-fetch", Button).disabled = True
        self._say(f"Fetching the host keys of {where}...")

        def work() -> None:
            from security import sandbox
            try:
                text, problem = sandbox.fetch_host_keys(host, port, user)
            except Exception as exc:  # noqa: BLE001 - shown under the form
                text, problem = "", f"No host key was fetched: {exc}"
            self.post_message(self.KeysFetched(where, text, problem))

        self.run_worker(work, thread=True, exit_on_error=False,
                        name="ssh-fetch", group="ssh-fetch")

    def on_ssh_form_screen_keys_fetched(self, message: KeysFetched) -> None:
        self.query_one("#ssh-fetch", Button).disabled = False
        keys = ssh_targets.host_keys(message.text)
        if message.problem or not keys:
            self._say(message.problem or f"No host key was fetched from "
                                         f"{message.where}.")
            return
        self._say("")
        self._offer(keys, message.where)

    def _copy_known(self) -> None:
        host, port, _user, problem = self._address()
        if problem:
            self._say(problem)
            return
        path = ssh_targets.known_hosts_path()
        where = ssh_targets.lookup_name(host, port)
        try:
            keys = ssh_targets.known_host_keys(host, port)
        except FileNotFoundError:
            self._say(f"There is no {path}.")
            return
        except OSError as exc:
            self._say(f"{path} could not be read ({exc.strerror or exc}).")
            return
        if not keys:
            self._say(f"{path} holds no key for {where}.")
            return
        self._say("")
        self._offer(keys, where)

    def _offer(self, keys: list, where: str) -> None:
        pinned = self.query_one("#ssh-host-key", TextArea).text
        self.app.push_screen(SshHostKeyScreen(keys, where=where,
                                              pinned=pinned), self._picked)

    def _picked(self, line) -> None:
        if line is None:
            return
        self.query_one("#ssh-host-key", TextArea).text = line
        self.query_one("#ssh-key-words", Static).update(
            Shown()(self._key_words(line, picked=True)))
        self._say("")

    def _text(self, widget_id: str) -> str:
        return self.query_one(f"#{widget_id}", Input).value.strip()

    def _answer(self, use: bool) -> dict:
        typed = {}
        for suffix, _words in SSH_SECRET_WORDS:
            dash = suffix.replace("_", "-")
            value = self.query_one(f"#ssh-secret-{dash}", Input).value
            clear = self.query(f"#ssh-clear-{dash}")
            if clear and clear.first(Checkbox).value:
                typed[suffix] = ""
            elif value.strip():
                typed[suffix] = value
            else:
                typed[suffix] = None
        return {
            "action": "save",
            "use": use,
            "name": self._text("ssh-name"),
            "host": self._text("ssh-host"),
            "user": self._text("ssh-user"),
            "port": self._text("ssh-port"),
            "identity_file": self._text("ssh-identity"),
            "remote_workspace": self._text("ssh-folder"),
            "host_key": self.query_one("#ssh-host-key", TextArea).text.strip(),
            "secrets": typed,
            "sudo_from_login": self.query_one("#ssh-sudo-from-login",
                                              Checkbox).value,
        }

    def _save(self, use: bool = False) -> None:
        answer = self._answer(use)
        problem = self._validate(answer)
        if problem:
            self.query_one("#ssh-error", Static).update(Shown()(problem))
            return
        self.dismiss(answer)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._save()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "ssh-save":
            self._save()
        elif event.button.id == "ssh-save-use":
            self._save(use=True)
        elif event.button.id == "ssh-delete":
            self.dismiss({"action": "delete"})
        elif event.button.id == "ssh-import":
            self._import()
        elif event.button.id == "ssh-fetch":
            self._fetch()
        elif event.button.id == "ssh-known-hosts":
            self._copy_known()
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)
