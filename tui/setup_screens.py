"""
tui/setup_screens.py

The guided installer's screens and the order they come in (ROADMAP_v4 §178).

A LIST OF STEPS, NOT A SEQUENCE (GI20). `Setup.steps` works out which steps a
route has, and each step is one screen that says how it was left: on to the
next, back, or not now. A later feature adds a `Step`.

NOTHING IS WRITTEN HERE UNTIL THE LAST SCREEN (GI11). Choices go into a
`config_edit.Draft`, so every list and editor shows them and Esc on any screen
leaves `config.yaml` as it was. The one exception is a key or a sign-in, which
`/connect` saves when that step ends.

What touches the app -- signing in, confirming, restarting -- comes in as
`Host`, the pattern `SettingsSource` set: this module draws and decides
nothing about the harness.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import NamedTuple

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, OptionList, Static
from textual.widgets.option_list import Option

import config_catalog
import config_edit
from core import setup
from tui.screens import Shown
from tui.settings_screens import SettingsScreen, SettingsSource

logger = logging.getLogger(__name__)

#: How a step was left.
NEXT, BACK, LATER, FULL, END = "next", "back", "later", "full", "end"

QUICK_ROUTE, FULL_ROUTE, REVIEW_ROUTE = "Quick setup", "Full setup", "What's new"

#: The groups Full setup walks through, a screen each. In the order a person
#: meets them, then any group that is not named here, so a new one is never
#: left out.
FULL_GROUPS = ("Models", "Protection", "Tools", "Shell and sandbox",
               "Spending and limits", "Research", "Sources and search",
               "Display")

#: The last group's level: none of its settings is an everyday one, and the
#: display is one of the things the owner asked for by name (GI8).
_ALL_SHOWN = ("Display",)

SAFETY = (
    "An agent that has file and shell tools can change and delete things on "
    "this computer. They are off until you turn them on.\n\n"
    "With Docker or Podman, shell commands run in a container that sees the "
    "workspace folder and nothing else of yours. The file tools work in that "
    "same folder, directly.\n\n"
    "Sources can be wrong, and so can a model that reads them. A research "
    "report says how well each claim is supported: check what you rely on.")


class Host(NamedTuple):
    """What the wizard asks of the app."""

    #: `(preset name)`: sign in or ask for its key, as `/connect` does.
    connect: Callable[[str], None]
    #: Where a key is kept here, as a sentence.
    keys_go: str
    #: Open the form for an endpoint of the person's own.
    custom: Callable[[], None]
    #: `[(preset name, provider, words)]` for what can be connected here.
    offers: Callable[[], list]
    #: The providers that are connected already, by name.
    connected: Callable[[], list]
    #: `(setup, name, add)`: open a setting's editor on the draft.
    edit: Callable[..., None]
    #: `(function, done)`: run one in a worker, and hand back its answer.
    work: Callable[..., None]
    #: `(setup)`: write the draft and restart, or a sentence saying why not.
    finish: Callable[[object], str]
    #: `(setup, settings, done)`: ask about the security settings among them.
    confirm: Callable[..., None]
    #: Put the shipped settings back, after asking.
    reset: Callable[[object], None]
    #: One line in the conversation.
    say: Callable[[str], None]


class Step(NamedTuple):
    name: str
    title: str
    screen: Callable[[object, str], ModalScreen]


class Setup:
    """One run of the installer: the route, the place in it and the draft."""

    def __init__(self, app, host: Host, why: str = setup.ASKED,
                 provider: str = "", model: str = "") -> None:
        self.app = app
        self.host = host
        self.why = why
        self.draft = config_edit.Draft()
        self.route = ""
        self.provider = provider
        self.model = model
        #: Whether that model was chosen in this run, and not only running.
        self.model_picked = False
        #: Whether a key or a sign-in was saved in this run.
        self.saved = False
        #: What a sign-in's provider starts people on, when it names one.
        self.suggested = ""
        self._steps: list = []
        self._at = 0
        self._screen = None

    # ---- The order -----------------------------------------------------------

    def open(self) -> None:
        new = setup.whats_new() if self.why != setup.FIRST else []
        if new:
            self._show(UpdateScreen(self, new), self._chose_route)
        else:
            self._show(WelcomeScreen(self), self._chose_route)

    def _chose_route(self, answer) -> None:
        if answer in (None, LATER):
            self.close()
        elif isinstance(answer, tuple):
            self._bring_over(answer[1])
        elif answer == "keep":
            self._leave("Kept your settings as they are.")
        elif answer == "reset":
            self.host.reset(self)
        else:
            self.start(answer)

    def start(self, route: str) -> None:
        self.route = route
        self._steps = self.steps(route)
        self._at = 0
        self._show_step()

    def steps(self, route: str) -> list:
        steps = []
        if "note" not in setup.steps_done():
            steps.append(Step("note", "Before you start", NoteScreen))
        if route == REVIEW_ROUTE:
            names = [row.name for row in setup.whats_new()]
            steps.append(Step("new", "What this version changed", lambda owner,
                              place: GroupScreen(owner, place, names=names)))
        else:
            steps += [Step("connect", "Connect a model", ConnectScreen),
                      Step("model", "Choose a model", ModelScreen)]
        if route == FULL_ROUTE:
            groups = [*FULL_GROUPS, *(
                group for group in config_catalog.GROUPS
                if group not in FULL_GROUPS
                and config_catalog.names(group, config_catalog.EVERYDAY))]
            for group in groups:
                if group == "Shell and sandbox":
                    steps.append(Step("sandbox", "Can commands be contained?",
                                      SandboxScreen))
                steps.append(Step(group, group, lambda owner, place, group=group:
                                  GroupScreen(owner, place, group=group)))
        steps.append(Step("finish", "Ready to start", FinishScreen))
        return steps

    def _show_step(self) -> None:
        step = self._steps[self._at]
        # Someone who signed in and closed this picks up at the model (GI20).
        if (step.name == "connect" and self.provider
                and "connect" in setup.steps_done() and self._at == 0
                and self.why == setup.FIRST):
            self._at += 1
            step = self._steps[self._at]
        place = f"{self.route}, step {self._at + 1} of {len(self._steps)}"
        self._show(step.screen(self, place), self._left)

    def _left(self, how) -> None:
        step = self._steps[self._at]
        if how == NEXT:
            if step.name in ("note", "connect"):
                setup.record(step.name)
            self._at += 1
        elif how == BACK:
            if self._at == 0:
                self._show(WelcomeScreen(self), self._chose_route)
                return
            self._at -= 1
        elif how == END:
            self._at = len(self._steps) - 1
        elif how == FULL:
            # What Quick setup took is in the draft, so its steps are done.
            self.route = FULL_ROUTE
            self._steps = self.steps(FULL_ROUTE)
            self._at = 1 + next(index for index, step in enumerate(self._steps)
                                if step.name == "model")
        else:
            self.close()
            return
        self._show_step()

    def _show(self, screen, then) -> None:
        self._screen = screen
        self.app.push_screen(screen, then)

    # ---- What the steps report -------------------------------------------------

    def turn_to(self, provider: str, suggested: str = "") -> None:
        """Another provider, so a model of the last one no longer counts."""
        self.provider, self.suggested, self.model = provider, suggested, ""
        self.model_picked = False

    def connected(self, provider: str, suggested: str = "") -> None:
        """`/connect` finished for *provider*: on to its models."""
        self.turn_to(provider, suggested)
        self.saved = True
        if isinstance(self._screen, ConnectScreen) and self._screen.is_attached:
            self._screen.dismiss(NEXT)

    def heard(self, text: str) -> None:
        """A line written to the conversation, which is behind this."""
        if self._screen is not None and self._screen.is_attached:
            self._screen.notice(text)

    def picked(self, model: str) -> None:
        self.model = model
        self.model_picked = True
        self.draft.set("default_provider", self.provider)
        self.draft.set("default_model", model)

    def _bring_over(self, install) -> None:
        folder, _version, settings = install
        self.route = "Your other install"
        self._steps = [Step("connect", "Connect a model", ConnectScreen),
                       Step("finish", "Ready to start", FinishScreen)]
        if self.provider:
            del self._steps[0]
        self._at = 0
        taken, left_out = {}, []
        for name, value in settings.items():
            try:
                self.draft.propose(name, value)
                taken[name] = value
            except (ValueError, OSError):
                left_out.append(name)

        def confirmed(allowed: dict) -> None:
            for name, value in allowed.items():
                try:
                    self.draft.set(name, value)
                except (ValueError, OSError):
                    left_out.append(name)
            if left_out:
                self.host.say(f"Not brought over from {folder}, because this "
                              f"version would refuse it: "
                              f"{', '.join(left_out)}.")
            self._show_step()

        self.host.confirm(self, taken, confirmed)

    # ---- Leaving ---------------------------------------------------------------

    def close(self) -> None:
        """Not now (GI5). It does not open by itself again (GI4)."""
        self._leave("Setup closed, and no setting was changed. "
                    + (f"{self.provider} stays connected. " if self.saved
                       else "") + "/setup opens it again.")

    def _leave(self, words: str) -> None:
        self.finished()
        self.host.say(words)

    def finished(self) -> None:
        import config_update

        setup.record(setup.FINISHED)
        config_update.forget_changes()
        self._screen = None
        self.app.setup = None


# ---------------------------------------------------------------------------
# ---- The screens ----------------------------------------------------------
# ---------------------------------------------------------------------------

class StepScreen(ModalScreen[object]):
    """The frame of a step: where you are, its body, one line of news, and
    the buttons. Dismisses with how it was left."""

    BINDINGS = [("escape", "later", "Not now")]

    title_text = ""
    buttons: tuple = (("Continue", NEXT, "success"), ("Back", BACK, "default"),
                      ("Not now", LATER, "default"))

    def __init__(self, owner: Setup, place: str = "") -> None:
        super().__init__()
        self.owner = owner
        self.place = place

    def compose(self) -> ComposeResult:
        yield Vertical(
            Label(Text(self.place or "Setup"), id="setup-place"),
            Label(Text(self.title_text), id="setup-title"),
            *self.body(),
            Static("", id="setup-notice"),
            Horizontal(*(Button(words, id=f"setup-{how}", variant=variant,
                                compact=True)
                         for words, how, variant in self.buttons),
                       id="setup-buttons"),
            id="setup-dialog")

    def body(self) -> list:
        return []

    def notice(self, text: str) -> None:
        self.query_one("#setup-notice", Static).update(Shown()(text))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        how = (event.button.id or "").removeprefix("setup-")
        event.stop()
        if how == NEXT:
            self.go_on()
        else:
            self.dismiss(how)

    def go_on(self) -> None:
        self.dismiss(NEXT)

    def action_later(self) -> None:
        self.dismiss(LATER)


def _choices(rows: list, between: str = "\n  ") -> OptionList:
    """`[(id, bold words, dim words)]` as a list to pick from. The words can
    hold a folder's name, so they are drawn as any outside text is."""
    shown = Shown()
    return OptionList(*(
        Option(Text.assemble((shown(words).plain, "bold"),
                             (f"{between}{shown(more).plain}" if more else "",
                              "dim")),
               id=name)
        for name, words, more in rows), id="setup-choices")


class WelcomeScreen(StepScreen):
    """The two routes (GI6), and another install's settings (GI18)."""

    title_text = "Set up Venastine"
    buttons = (("Not now", LATER, "default"),)

    def body(self) -> list:
        import config_update

        self._installs = config_update.other_installs()
        rows = [(QUICK_ROUTE, QUICK_ROUTE,
                 "A provider, a key or a sign-in, and a model."),
                (FULL_ROUTE, FULL_ROUTE,
                 "The same, then tools, limits, research and the rest. Skip "
                 "what you like.")]
        rows += [(f"install-{index}",
                  f"Bring settings from {folder}",
                  f"{len(settings)} changed there"
                  + (f", in version {version}" if version else ""))
                 for index, (folder, version, settings)
                 in enumerate(self._installs)]
        return [Static("No setting is written until the last screen, and a "
                       "key is saved when you give it. Everything here can be "
                       "changed later.",
                       id="setup-words"),
                _choices(rows)]

    def on_mount(self) -> None:
        self.query_one("#setup-choices", OptionList).focus()

    def on_option_list_option_selected(self, event) -> None:
        name = event.option_id or ""
        if name.startswith("install-"):
            self.dismiss(("install", self._installs[int(name[8:])]))
        else:
            self.dismiss(name)


class NoteScreen(StepScreen):
    """The safety note, once (GI10). It accepts nothing."""

    title_text = "Before you start"
    buttons = (("Got it", NEXT, "success"), ("Not now", LATER, "default"))

    def body(self) -> list:
        return [VerticalScroll(Static(SAFETY), id="setup-words-box")]

    def on_mount(self) -> None:
        self.query_one("#setup-next", Button).focus()


class ConnectScreen(StepScreen):
    title_text = "Connect a model"
    buttons = (("Back", BACK, "default"), ("Not now", LATER, "default"))

    def body(self) -> list:
        owner = self.owner
        rows = []
        if owner.provider:
            rows.append(("keep", f"Keep {owner.provider}",
                         "Connected already"))
        rows += [(f"use-{name}", f"Use {name}", "Connected already")
                 for name in owner.host.connected() if name != owner.provider]
        rows += [(f"offer-{name}", words, how)
                 for name, words, how in owner.host.offers()]
        rows.append(("custom", "Another endpoint",
                     "OpenAI-compatible, or on this computer"))
        return [Static(f"Which provider answers? {owner.host.keys_go}",
                       id="setup-words"),
                _choices(rows, between="  ")]

    def on_mount(self) -> None:
        self.query_one("#setup-choices", OptionList).focus()

    def on_option_list_option_selected(self, event) -> None:
        name = event.option_id or ""
        if name == "keep":
            self.dismiss(NEXT)
        elif name.startswith("use-"):
            self.owner.turn_to(name.removeprefix("use-"))
            self.dismiss(NEXT)
        elif name == "custom":
            self.owner.host.custom()
        else:
            self.owner.host.connect(name.removeprefix("offer-"))


#: How many models the list draws at once; typing narrows it.
_MODELS_SHOWN = 200


class ModelScreen(StepScreen):
    title_text = "Choose a model"

    def body(self) -> list:
        self._models: tuple = ()
        self._found: list = []
        return [Static(f"Asking {self.owner.provider} for its models...",
                       id="setup-words"),
                Input(value=self.owner.model or self.owner.suggested,
                      placeholder="Type a model's name, or part of one",
                      id="setup-model", compact=True),
                OptionList(id="setup-choices")]

    def on_mount(self) -> None:
        self.query_one("#setup-model", Input).focus()
        provider = self.owner.provider
        self.owner.host.work(lambda: setup.check_key(provider), self._checked)

    def _checked(self, check) -> None:
        if not self.is_attached:
            return
        self._models = check.models
        words = check.says
        if check.works is False:
            words += " Go back to enter another one."
        elif not check.models:
            words += " Type the model's name as the provider writes it."
        self.query_one("#setup-words", Static).update(Shown()(words))
        self._draw(everything=True)

    def _draw(self, everything: bool = False) -> None:
        typed = self.query_one("#setup-model", Input).value.strip().lower()
        found = [name for name in self._models
                 if everything or typed in name.lower()]
        listing = self.query_one("#setup-choices", OptionList)
        listing.clear_options()
        shown = Shown()
        listing.add_options([Option(shown(name), id=f"m{index}") for
                             index, name in enumerate(found[:_MODELS_SHOWN])])
        self._found = found
        if len(found) > _MODELS_SHOWN:
            self.notice(f"{_MODELS_SHOWN} of {len(found)}. Type a part of the "
                        f"name to narrow it.")
        else:
            self.notice("")

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.has_focus:
            self._draw()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """Enter takes a name that is on the list. A part of one goes to the
        list instead, and a name that is not on it needs Continue, so a
        half-typed name is not written as a model."""
        typed = event.value.strip()
        if not self._models or typed in self._models or not typed:
            self.go_on()
        elif self._found:
            self._into_the_list()
        else:
            self.notice(f"{typed} is not on the list. Continue uses it anyway.")

    def _into_the_list(self) -> None:
        listing = self.query_one("#setup-choices", OptionList)
        if listing.highlighted is None and listing.option_count:
            listing.highlighted = 0
        listing.focus()

    def on_option_list_option_selected(self, event) -> None:
        self.query_one("#setup-model", Input).value = self._found[
            event.option_index]
        self.go_on()

    def on_key(self, event) -> None:
        if event.key == "down" and self.query_one(
                "#setup-model", Input).has_focus and self._models:
            event.stop()
            self._into_the_list()

    def go_on(self) -> None:
        model = self.query_one("#setup-model", Input).value.strip()
        if not model:
            self.notice("Pick a model from the list, or type its name.")
            return
        try:
            self.owner.picked(model)
        except (ValueError, OSError) as exc:
            self.notice(str(exc))
            return
        self.dismiss(NEXT)


class SandboxScreen(StepScreen):
    """GI15. Skipping it is Continue, and it never offers this computer's own
    shell instead."""

    title_text = "Can commands be contained?"

    def body(self) -> list:
        return [VerticalScroll(Static(
            "Looking for Docker, then Podman. This can take some seconds. "
            "Continue skips it.", id="setup-words"), id="setup-words-box")]

    def on_mount(self) -> None:
        self.query_one("#setup-next", Button).focus()
        self.owner.host.work(setup.check_sandbox, self._checked)

    def _checked(self, answer) -> None:
        if self.is_attached:
            self.query_one("#setup-words", Static).update(Shown()(answer[1]))


_ADVANCED = "\nadvanced"


class GroupScreen(SettingsScreen):
    """One group's settings, over the draft (GI9): `/config`'s list and its
    editors, with the everyday ones first and a row for the others."""

    def __init__(self, owner: Setup, place: str, group: str = "",
                 names: list | None = None) -> None:
        super().__init__(draft_source(owner))
        self.owner = owner
        self.place = place
        self._group = group
        self._names = names
        self._everything = group in _ALL_SHOWN

    def compose(self) -> ComposeResult:
        title = self._group or "What this version changed"
        words = config_catalog.GROUPS.get(self._group, "")
        yield Vertical(
            Label(Text(self.place), id="setup-place"),
            Label(Text.assemble((title, "bold"),
                                (f"  {words}" if words else "", "dim")),
                  id="settings-title"),
            Input(placeholder="Search all settings",
                  id="settings-search", compact=True),
            OptionList(id="settings-list"),
            Static("", id="settings-notice"),
            Horizontal(
                Button("Continue", id="setup-next", variant="success",
                       compact=True),
                Button("Back", id="setup-back", compact=True),
                Button("Skip the rest", id="setup-end", compact=True),
                Button("Not now", id="setup-later", compact=True),
                id="setup-buttons"),
            id="settings-dialog")

    def on_mount(self) -> None:
        super().on_mount()
        self.query_one("#settings-list", OptionList).focus()

    def _options(self, shown: Shown) -> list:
        if self._text:
            return super()._options(shown)
        rows = {row.name: row for row in self._source.rows()}
        if self._names is not None:
            return [self._setting(rows[name], shown) for name in self._names
                    if name in rows]
        level = "" if self._everything else config_catalog.EVERYDAY
        options = [self._setting(rows[name], shown) for name in
                   config_catalog.names(self._group, level) if name in rows]
        rest = len(config_catalog.names(self._group, config_catalog.ADVANCED))
        if rest and self._group not in _ALL_SHOWN:
            options.append(Option(Text(
                "Show the everyday ones only" if self._everything
                else f"Show {rest} advanced ones too"), id=_ADVANCED))
        return options

    def on_option_list_option_selected(
            self, event: OptionList.OptionSelected) -> None:
        if event.option_id == _ADVANCED:
            event.stop()
            self._everything = not self._everything
            self.refresh_rows()
            return
        super().on_option_list_option_selected(event)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss((event.button.id or "").removeprefix("setup-"))

    def action_cancel(self) -> None:
        self.dismiss(LATER)


def draft_source(owner: Setup) -> SettingsSource:
    """`/config`'s list, reading what has been chosen so far."""
    from tui.settings_screens import Marks

    draft = owner.draft

    def rows() -> list:
        with draft.reading():
            return config_edit.catalogue()

    def search(text: str) -> list:
        with draft.reading():
            return config_edit.search(text)

    def marks(row) -> Marks:
        key = config_edit.authority_key(row.name)
        return Marks(changed=draft.touches(row.name),
                     confirms=key is not None
                     and key not in config_edit.WARNED_KEYS)

    return SettingsSource(
        rows=rows, search=search, marks=marks,
        edit=lambda name, add="": owner.host.edit(owner, name, add))


class FinishScreen(StepScreen):
    """Everything that is about to change (GI11), and what is on and off."""

    title_text = "Ready to start"

    def __init__(self, owner: Setup, place: str) -> None:
        super().__init__(owner, place)
        more = ((("Continue to Full setup", FULL, "default"),)
                if owner.route == QUICK_ROUTE else ())
        self.buttons = (("Start", NEXT, "success"), *more,
                        ("Back", BACK, "default"),
                        ("Not now", LATER, "default"))

    def body(self) -> list:
        shown = Shown()
        return [VerticalScroll(Static(shown("\n".join(self.lines())),
                                      id="setup-words"),
                               id="setup-words-box"), *shown.warnings()]

    def lines(self) -> list:
        draft = self.owner.draft
        changes = draft.differences()
        lines = ["This will be written to config.yaml:"] if changes else [
            "No setting changes."]
        lines += [f"  {name}: {config_edit.shown(before)} → "
                  f"{config_edit.shown(after)}"
                  for name, before, after in changes]
        with draft.reading():
            tools = config_edit.file_value("tools")
        on = [tool for tool, word in tools.items() if word != "disabled"]
        off = [tool for tool, word in tools.items() if word == "disabled"]
        return lines + ["", f"Tools that are on: {', '.join(on) or 'none'}.",
                        f"Tools that are off: {', '.join(off) or 'none'}.",
                        "/config changes any of them."]

    def on_mount(self) -> None:
        self.query_one("#setup-next", Button).focus()

    def go_on(self) -> None:
        problem = self.owner.host.finish(self.owner)
        if problem:
            self.notice(problem)


class UpdateScreen(StepScreen):
    """After an update (GI3): keep, review, walk through, or start over."""

    title_text = "This version changed settings you may care about"
    buttons = ()

    def __init__(self, owner: Setup, new: list) -> None:
        super().__init__(owner, "What's new")
        self._new = new

    def body(self) -> list:
        import config_update

        lines = [f"  {row.name}: "
                 + ("new, " if row.added
                    else f"was {config_edit.shown(row.before)}, now ")
                 + config_edit.shown(row.after)
                 + ("  [security]" if row.security else "")
                 for row in self._new]
        rows = [("keep", "Keep as is", "Your settings stay, and the new ones "
                                       "are at their defaults."),
                (REVIEW_ROUTE, "Review what's new", ""),
                (FULL_ROUTE, "Walk through everything", "")]
        if config_update.shipped_text() is not None:
            rows.append(("reset", "Start over with the shipped settings",
                         "Your file is kept beside it. Keys, chats and "
                         "settings.json stay."))
        return [VerticalScroll(Static(Shown()("\n".join(lines))),
                               id="setup-words-box"), _choices(rows)]

    def on_mount(self) -> None:
        self.query_one("#setup-choices", OptionList).focus()

    def on_option_list_option_selected(self, event) -> None:
        self.dismiss(event.option_id)

    def action_later(self) -> None:
        self.dismiss("keep")
