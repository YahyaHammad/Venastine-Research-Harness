"""tui/settings_screens.py

ROADMAP_v4 §177 (CV15 to CV18). The list that `/config` opens, and the editor
behind each row of it.

WHAT IS NOT HERE. What a setting is, takes, holds and permits is
`config_edit`'s, the authority question is `ConfirmScreen`'s, and the write is
`tui/app.py`'s `_config_apply`, which the typed `/config <name> <value>` goes
through as well. A screen that wrote config.yaml itself would be a second way
past the confirmation. So the list asks for its rows, and an editor dismisses
with the value somebody made.

ANYTHING FROM A FILE IS DRAWN THROUGH A `Shown`, for the reason
`tui/screens.py` opens with: these rows hold what a person, or something with
their editor open, put in config.yaml.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import NamedTuple, Optional

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, OptionList, Static
from textual.widgets.option_list import Option

import config_catalog
import config_edit
import config_schema
from tui.screens import Shown

#: The rows that are not settings. A leading space, which no name can have.
_ALL = " all"
_EVERYDAY = " everyday"
_PLUGINS = " plugins"
_ADD = " add "


class Marks(NamedTuple):
    """What one row says beside its value (CV17)."""

    changed: bool = False
    confirms: bool = False
    pending: bool = False
    overridden: str = ""

    def words(self) -> list:
        return [word for word in (
            "waiting for a restart" if self.pending else "",
            "changed" if self.changed else "",
            "asks first" if self.confirms else "",
            f"overridden by {self.overridden}" if self.overridden else "",
        ) if word]


class SettingsSource(NamedTuple):
    """What the list asks the app for, and what it hands back."""

    #: Every row `config_edit.catalogue()` has, entries included.
    rows: Callable[[], list]
    #: `(text) -> rows` for the search box, over all of them.
    search: Callable[[str], list]
    marks: Callable[[object], Marks]
    #: `(name)`: open the editor for it. `name` may be an entry that is not
    #: there yet, which is what the "Add" rows send with `add` set.
    edit: Callable[..., None]


class SettingsScreen(ModalScreen[object]):
    """Every setting in config.yaml, everyday ones first (CV16).

    Dismisses with None. It stays open while its rows are edited, so changing
    five settings is one visit and one question about a restart, which the
    app asks when this closes and `written` is not empty.
    """

    BINDINGS = [("escape", "cancel", "Close")]

    def __init__(self, source: SettingsSource, inside: str = ""):
        super().__init__()
        self._source = source
        self._inside = inside
        self._everything = bool(inside)
        self._text = ""
        self.written: list = []

    def compose(self) -> ComposeResult:
        title = (f"Settings: {self._inside}" if self._inside
                 else "Settings in config.yaml")
        yield Vertical(
            Label(Text(title), id="settings-title"),
            Input(placeholder="Search by name or by what it does",
                  id="settings-search", compact=True),
            OptionList(id="settings-list"),
            Static("", id="settings-notice"),
            id="settings-dialog")

    def on_mount(self) -> None:
        self.app.settings_lists = (*getattr(self.app, "settings_lists", ()),
                                   self)
        self.refresh_rows()
        self.query_one("#settings-search", Input).focus()

    def on_unmount(self) -> None:
        self.app.settings_lists = tuple(
            screen for screen in self.app.settings_lists
            if screen is not self)

    # ---- The rows ----------------------------------------------------------

    def refresh_rows(self) -> None:
        """Read the settings again and draw them, keeping the place."""
        listing = self.query_one("#settings-list", OptionList)
        at = listing.highlighted
        kept = (listing.get_option_at_index(at).id
                if at is not None and at < listing.option_count else None)
        shown = Shown()
        try:
            options = self._options(shown)
        except (ValueError, OSError) as exc:
            # The file moved under the session: the reader's own sentence.
            options = []
            self.notice(str(exc))
        listing.clear_options()
        listing.add_options(options)
        ids = [option.id for option in options]
        if kept in ids:
            listing.highlighted = ids.index(kept)
        else:
            listing.highlighted = next(
                (index for index, option in enumerate(options)
                 if not option.disabled), None)

    def _options(self, shown: Shown) -> list:
        if self._text:
            found = [row for row in self._source.search(self._text)
                     if self._belongs(row)]
            return ([self._setting(row, shown, advanced=True)
                     for row in found]
                    or [Option(Text("Nothing matches."), disabled=True)])
        rows = self._source.rows()
        if self._inside:
            return self._entries(rows, shown)
        settings = {row.name: row for row in rows if "." not in row.name}
        level = "" if self._everything else config_catalog.EVERYDAY
        options = []
        for group in config_catalog.GROUPS:
            names = [name for name in config_catalog.names(group, level)
                     if name in settings]
            if not names:
                continue
            options.append(Option(Text(group, style="bold underline"),
                                  disabled=True))
            options.extend(self._setting(settings[name], shown)
                           for name in names)
        options.append(
            Option(Text("Show the everyday settings only"), id=_EVERYDAY)
            if self._everything else
            Option(Text(f"Show all {len(settings)} settings"), id=_ALL))
        options.append(Option(Text(
            "A plugin's own settings: /plugin config <name>"), id=_PLUGINS))
        return options

    def _belongs(self, row) -> bool:
        return not self._inside or row.name.startswith(f"{self._inside}.")

    def _entries(self, rows: list, shown: Shown) -> list:
        options = [self._setting(row, shown) for row in rows
                   if row.name.startswith(f"{self._inside}.")]
        return options + [
            Option(Text(f"Add {words}"), id=f"{_ADD}{part}")
            for part, words in ADDABLE.get(self._inside, {}).items()]

    def _setting(self, row, shown: Shown, advanced: bool = False) -> Option:
        words = self._source.marks(row).words()
        entry = "." in row.name
        if advanced and row.setting.level == config_catalog.ADVANCED:
            words.append("advanced")
        line = Text.assemble(
            (shown(row.name).plain, "bold"), "  ",
            shown(row.says),
            (f"  [{', '.join(words)}]" if words else "", "italic"))
        if not entry:
            line.append(f"\n  {row.setting.summary}", style="dim")
        return Option(line, id=row.name)

    # ---- What a person does --------------------------------------------------

    def notice(self, text: str) -> None:
        """One line under the list: what was written, or why it was not."""
        self.query_one("#settings-notice", Static).update(Shown()(text))

    def on_input_changed(self, event: Input.Changed) -> None:
        self._text = event.value.strip()
        self.refresh_rows()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.query_one("#settings-list", OptionList).focus()

    def on_key(self, event) -> None:
        if event.key == "down" and self.query_one(
                "#settings-search", Input).has_focus:
            event.stop()
            self.query_one("#settings-list", OptionList).focus()

    def on_option_list_option_selected(
            self, event: OptionList.OptionSelected) -> None:
        name = event.option_id
        if name in (_ALL, _EVERYDAY):
            self._everything = name == _ALL
            self.refresh_rows()
        elif name == _PLUGINS:
            self.notice("Close this and type /plugin config <name>. /plugin "
                        "list says which are installed.")
        elif name in ("tools", *config_schema.OPEN_TABLES):
            self.app.push_screen(SettingsScreen(self._source, name),
                                 self._came_back)
        elif name and name.startswith(_ADD):
            self._source.edit(self._inside, add=name.removeprefix(_ADD))
        elif name:
            self._source.edit(name)

    def _came_back(self, written) -> None:
        self.written.extend(written or ())
        self.refresh_rows()

    def action_cancel(self) -> None:
        self.dismiss(self.written)


#: `{table: {part: what the row that adds one says}}` for the tables a person
#: fills. For `models` the part is the fact, for `sites` the kind of entry.
ADDABLE = {
    "sites": {"domains": "a website",
              "classes": "a kind of website and its score",
              "venues": "a kind of publication and its credit"},
    "models": {"context_window": "a model's context window",
               "effort_levels": "a model's effort levels",
               "sampling_params": "whether a model takes temperature",
               "similarity": "an embedding model's similarity band",
               "embed_prefixes": "an embedding model's prefixes",
               "google_thinking_tokens": "Google's thinking budgets"},
}

#: What the field that names a new entry asks for.
_NAME_WORDS = {"domains": "Website, for example example.org",
               "classes": "Kind of website, one word",
               "venues": "Kind of publication, as OpenAlex names it"}


class SettingEditor(ModalScreen[object]):
    """One setting, with the editor its shape needs (CV18).

    Dismisses with None, or `(name, value)`, where *value* is what
    `config_edit.propose` takes. `check(name, value)` is a dry run that
    answers with the sentence saying why not, drawn under the field, so a
    refused value costs no retyping.

    `add` is the part of an open table a new entry goes in: the editor then
    asks for its name as well.
    """

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, row, lines: list, check: Callable, add: str = ""):
        super().__init__()
        self._row = row
        self._lines = lines
        self._check = check
        self._add = add
        self._items = [_as_item(item) for item in row.in_file or ()] \
            if row.kind in ("words", "ordered") else []

    @property
    def _listed(self) -> bool:
        return self._row.kind in ("words", "ordered")

    def compose(self) -> ComposeResult:
        shown = Shown()
        row = self._row
        title = (f"Add {ADDABLE[row.name.partition('.')[0]][self._add]}"
                 if self._add else row.name)
        body = list(self._fields(shown))
        yield Vertical(
            Label(shown(title), id="setting-title"),
            VerticalScroll(Static(shown("\n".join(self._lines)),
                                  id="setting-words"),
                           id="setting-words-box"),
            *body,
            Static("", id="setting-error"),
            *shown.warnings(),
            Horizontal(*self._buttons(), id="setting-buttons"),
            id="setting-dialog")

    def _fields(self, shown: Shown):
        row = self._row
        if self._add:
            yield Input(placeholder=_NAME_WORDS.get(
                self._add, "Model name, or default for every other model"),
                id="setting-name", compact=True)
        if row.choices:
            yield OptionList(
                *[Option(Text(choice), id=choice) for choice in row.choices],
                id="setting-choices")
        elif self._listed:
            yield OptionList(*self._item_options(), id="setting-items")
            yield Input(placeholder="PROVIDER model" if row.name
                        == "ensemble_models" else "Type one to add, then Enter",
                        id="setting-value", compact=True)
        elif row.kind == "pair":
            now = row.in_file or {}
            yield Input(value=shown(" ".join(filter(None, (
                now.get("provider_name"), now.get("model"))))).plain,
                placeholder="PROVIDER model", id="setting-value",
                compact=True)
        elif row.kind == "table":
            for index, (entry, value) in enumerate(row.in_file.items()):
                yield Label(shown(str(entry)))
                yield Input(value=shown(str(value)).plain,
                            id=f"setting-entry-{index}", compact=True)
        else:
            yield Input(value=shown(_typed(row.in_file)).plain,
                        placeholder=row.values, id="setting-value",
                        compact=True)

    def _buttons(self) -> list:
        row = self._row
        buttons = []
        if not row.choices:
            buttons.append(Button("Save", variant="success",
                                  id="setting-save", compact=True))
        if self._listed:
            buttons.append(Button("Remove", id="setting-drop", compact=True))
        if row.kind == "ordered":
            buttons += [Button("Up", id="setting-up", compact=True),
                        Button("Down", id="setting-down", compact=True)]
        if row.nullable and not self._add:
            buttons.append(Button("No value", id="setting-none",
                                  compact=True))
        if row.removable and not self._add:
            buttons.append(Button("Take it out", variant="error",
                                  id="setting-remove", compact=True))
        return buttons + [Button("Cancel", id="setting-cancel", compact=True)]

    def on_mount(self) -> None:
        row = self._row
        if row.choices and not self._add:
            choices = self.query_one("#setting-choices", OptionList)
            now = config_edit.shown(row.in_file)
            if now in row.choices:
                choices.highlighted = row.choices.index(now)
            choices.focus()
        else:
            self.query(Input).first().focus()

    # ---- Lists ---------------------------------------------------------------

    def _item_options(self) -> list:
        shown = Shown()
        return [Option(shown(config_edit.shown(item))) for item in self._items]

    def _redraw(self, at: int) -> None:
        listing = self.query_one("#setting-items", OptionList)
        listing.clear_options()
        listing.add_options(self._item_options())
        if self._items:
            listing.highlighted = max(0, min(at, len(self._items) - 1))

    def _add_item(self) -> None:
        field = self.query_one("#setting-value", Input)
        text = field.value.strip()
        if not text:
            return
        try:
            grown = config_edit.parse_value(self._row, f"add {text}")
        except ValueError as exc:
            self._say(str(exc))
            return
        fresh = [item for item in grown if item not in (self._row.in_file
                                                        or [])]
        self._items += [item for item in fresh if item not in self._items]
        field.value = ""
        self._say("")
        self._redraw(len(self._items) - 1)

    def _move(self, button: str) -> None:
        at = self.query_one("#setting-items", OptionList).highlighted
        if at is None or not self._items:
            return
        if button == "setting-drop":
            del self._items[at]
        else:
            to = at + (-1 if button == "setting-up" else 1)
            if not 0 <= to < len(self._items):
                return
            self._items[at], self._items[to] = self._items[to], self._items[at]
            at = to
        self._redraw(at)

    # ---- Saving --------------------------------------------------------------

    def _say(self, text: str) -> None:
        self.query_one("#setting-error", Static).update(Shown()(text))

    def _entry_name(self) -> str:
        if not self._add:
            return self._row.name
        typed = self.query_one("#setting-name", Input).value.strip()
        if not typed:
            raise ValueError("Say its name first.")
        root = self._row.name.partition(".")[0]
        return (f"{root}.{typed}.{self._add}" if root == "models"
                else f"{root}.{self._add}.{typed}")

    def _value(self):
        row = self._row
        if self._listed:
            if self.query_one("#setting-value", Input).value.strip():
                self._add_item()
            return self._items or (None if row.nullable else [])
        if row.kind == "table":
            values = {}
            for index, entry in enumerate(row.in_file):
                text = self.query_one(f"#setting-entry-{index}",
                                      Input).value.strip()
                try:
                    values[entry] = float(text)
                except ValueError:
                    raise ValueError(f"{entry} takes a number, got "
                                     f"{text or 'nothing'}.") from None
            return values
        text = self.query_one("#setting-value", Input).value.strip()
        if not text:
            raise ValueError(f"Takes {row.values}.")
        if row.kind == "pair":
            return text
        return config_edit.parse_value(row, text)

    def _finish(self, make: Callable) -> None:
        try:
            name, value = self._entry_name(), make()
        except ValueError as exc:
            self._say(str(exc))
            return
        problem = self._check(name, value)
        if problem:
            self._say(problem)
            return
        self.dismiss((name, value))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        pressed = event.button.id
        if pressed == "setting-cancel":
            self.dismiss(None)
        elif pressed == "setting-save":
            self._finish(self._value)
        elif pressed == "setting-none":
            self._finish(lambda: None)
        elif pressed == "setting-remove":
            self._finish(lambda: config_edit.REMOVED)
        else:
            self._move(pressed)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if self._listed and event.value.strip():
            self._add_item()
        elif not self._row.choices:
            self._finish(self._value)

    def on_option_list_option_selected(
            self, event: OptionList.OptionSelected) -> None:
        if event.option_list.id == "setting-choices":
            self._finish(lambda: config_edit.parse_value(
                self._row, event.option_id))

    def action_cancel(self) -> None:
        self.dismiss(None)


def _as_item(item):
    """An entry of a list as plain data, so that two of them compare."""
    return dict(item) if isinstance(item, dict) else item


def _typed(value) -> str:
    """A value the way its field takes it typed."""
    if value is None:
        return ""
    if isinstance(value, dict):
        if set(value) == {"floor", "ceiling"}:
            return f"{value['floor']} {value['ceiling']}"
        return " ".join(f"{key}={item}" for key, item in value.items())
    if isinstance(value, list):
        return " ".join(str(item) for item in value) or "[]"
    return config_edit.shown(value)


def settings_screen(app) -> Optional[SettingsScreen]:
    """The settings list open on *app*, the innermost one, or None."""
    lists = getattr(app, "settings_lists", ())
    return lists[-1] if lists else None
