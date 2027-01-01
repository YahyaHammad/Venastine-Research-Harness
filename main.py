"""
main.py

Interactive CLI entry point (ROADMAP §1). Two modes:

  $ python main.py                                    # new chat thread
  $ python main.py --thread <uuid>                    # resume a thread
  $ python main.py --mode research "some query"       # deep-research pipeline
  $ python main.py --provider OPENAI --model gpt-5.1  # override defaults

Chat mode runs a read/print loop with tool use, reading through the one
_StdinReader every prompt in this module shares (§29 N1). Ctrl+C or Ctrl+D
to exit. The thread id is printed after the first response so it can be
resumed later with --thread.

Research mode runs the full ten-pass pipeline and prints the final
report + trace log.

A feature-rich Textual TUI is planned as a separate effort; this CLI is
the permanent fallback entry point.
"""

import argparse
import logging
import os
import signal
import sys
import threading
import time
from uuid import UUID

# ROADMAP_v3 §146 (BN1, BN10). FIRST, before any import below: importing the
# shell tool already starts `pwsh` by name, and a program named without a
# folder is otherwise looked for in the current folder, the workspace: always
# on Windows, and elsewhere where PATH names it.
from security import program_lookup

program_lookup.keep_current_folder_out()

import config
import config_edit
import config_schema
import config_update
import core.reasoning.pipeline_storage  # noqa: F401 -- registers PipelineRunRecord

# Importing these for their SIDE EFFECT, and the side effect is load-bearing:
# a SQLModel table class registers on SQLModel.metadata when its module is
# imported, and create_db_and_tables() creates only what is registered by the
# time it runs. database.py deliberately knows nothing about what tables exist
# (ARCHITECTURE §4.4), so declaring them is the entry point's job.
#
# storage was already reaching metadata by luck -- core.loop -> core.memory ->
# storage, above. pipeline_storage was NOT: main.py imports the orchestrator
# lazily inside run_research(), which is after create_db_and_tables() has
# already run, so a FRESH database never got a pipelinerunrecord table and the
# first research run died on "no such table". Do not "tidy" these away.
import storage  # noqa: F401 -- registers ConversationThread, MessageLog
from agents.manager import GRILL_ME_TASK
from cli_commands import (
    ChatSession,
    attach_summary,
    forget_memory,
    print_memories,
    run_command,
)
from core import (
    ansi,
    config_loader,
    live_runs,
    presets,
    shell_sessions,
    workspace_trust,
)
from core.cancel import CancelToken
from core.loop import (
    DEFAULT_PROVIDER,
    EMPTY_REPLY_END,
    HARNESS_EMPTY_REPLY,
    HARNESS_REASONING_ONLY,
    REASONING_ONLY_END,
    RunAgentLoop,
    advertisement_facts,
    agent_turn,
    stop_note,
)
from core.memory import INPUT_ESTIMATED
from core.reasoning import question_guide
from core.reasoning.authorization import GRANT_PICKER
from core.replay import (
    EMPTY_REPLY_LINE,
    reasoning_text,
    replay_entries,
    step_entries,
)
from database import create_db_and_tables, engine
from logging_setup import configure_logging
from security import posture, protected_paths

logger = logging.getLogger(__name__)

#: ROADMAP_v3 §98. What a bare `--resume` parses to: list the runs that can be
#: resumed rather than resume one. A sentinel, not a string, so no run id can
#: collide with it -- GRANT_PICKER's shape, one flag over.
RESUME_LIST = object()


class _Visible:
    """Every untrusted string one prompt prints, and whether any of them
    tried to redraw it (batch 152).

    THE CLI PRINTS MODEL TEXT TO A TERMINAL, which is the one thing
    `core/ansi.py` exists to make safe, and until this batch only the pty
    and the TUI transcript went through it. The params block was already
    safe -- `_render_params` runs `json.dumps`, which emits an escape as
    `\\u001b` -- and the three lines the user actually decides on were
    plain f-strings. Measured through the real channel: an approval
    headline carrying CSI `2K` reached stdout with the introducer intact,
    and CSI `2K` erases the row the approved command was drawn on.

    ONE OBJECT PER PROMPT rather than one call per string, because the
    count belongs to the QUESTION and not to any one field: the user is
    told once that something in this call tried to redraw the prompt, not
    once per field that did. `tui/widgets.py` keeps the same count for the
    same reason and `tui/app.py` reads it, which is the layer that knows
    whose text it was; here that layer is the handler.

    SAID OUT LOUD, not swallowed. A silent strip leaves the display honest
    and the user ignorant of the attempt, and the attempt is information
    they are entitled to while deciding -- nothing a tool legitimately
    needs to do involves moving the cursor inside a consent prompt. On the
    paths where nothing is being decided (a replayed thread, a research
    pass's progress lines) the strip is silent, because there is no
    decision for the warning to inform.
    """

    def __init__(self, reveal: bool = False) -> None:
        self.controls = 0
        # AN APPROVAL ALSO REVEALS what draws text out of order or not at
        # all -- bidi overrides, zero-width and tag characters -- as
        # `<U+202E>` (TECHNICAL_DEBT 104, batch 160). Only an approval, by
        # owner ruling: elsewhere those characters are somebody's Arabic,
        # Persian or emoji, and `core/ansi.reveal_invisible_counted` says
        # why the trade reverses where a person is authorising a command.
        self._reveal = reveal
        self.revealed = 0

    def __call__(self, text) -> str:
        clean, removed = ansi.for_display_counted(text)
        self.controls += removed
        if self._reveal:
            clean, shown = ansi.reveal_invisible_counted(clean)
            self.revealed += shown
        return clean

    def warn(self) -> None:
        """One line per kind, immediately above the question, or nothing.
        The words are `core/ansi`'s, which the TUI's modals print too
        (ROADMAP_v3 §145, TM2)."""
        for line in (ansi.controls_removed_line(self.controls),
                     ansi.characters_revealed_line(self.revealed)):
            if line:
                print(f"  [!] {line}")


#: ROADMAP_v3 §142 (LE3): the warning sign, and what stands in for it.
WARNING_SIGN = "\N{WARNING SIGN}"
WARNING_FALLBACK = "(!)"


def _warning_mark(stream=None) -> str:
    """The warning sign, or `(!)` where *stream* (stdout) cannot encode it.

    MEASURED, not assumed: on Windows a redirected stdout is the locale's
    cp1252, and printing U+26A0 there raises UnicodeEncodeError -- which
    would end the run on the one prompt that most needs to reach the user.
    A console stream is UTF-8 and takes it.
    """
    stream = sys.stdout if stream is None else stream
    try:
        WARNING_SIGN.encode(getattr(stream, "encoding", None) or "ascii")
    except (LookupError, UnicodeEncodeError):
        return WARNING_FALLBACK
    return WARNING_SIGN


def _uuid_type(value: str) -> UUID:
    """Argparse type validator for --thread. Produces a clear CLI error
    for a malformed UUID instead of a traceback from deep in storage."""
    try:
        return UUID(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"'{value}' is not a valid UUID. "
            f"Thread ids look like: 550e8400-e29b-41d4-a716-446655440000"
        )


def _print_replay(thread_id: UUID) -> None:
    """Print a resumed thread's history (§27 T5).

    Labels match the live chat loop's own -- "You:" / "Agent:" -- so a
    replayed turn and a fresh one are not two different-looking things in
    the same scrollback. What may be shown is core/replay.py's decision,
    not this function's; the shells must not disagree about that.

    §44's reasoning entries get a label of their own. Unlabelled they
    would arrive under the same anonymous indent as a tool line, and a
    paragraph of prose reading as a tool call is worse than not showing
    it. D12 keeps this shell a real fallback, so it renders what the TUI
    renders -- it simply has no tui.show_thinking to consult.
    """
    try:
        entries = replay_entries(thread_id)
    except Exception as e:  # noqa: BLE001 -- a display failure must not
        # stop the session: the thread is loaded and usable either way.
        logger.warning("Could not replay thread %s: %s", thread_id, e)
        print("[could not replay this thread's history: "
              f"{ansi.for_display(e)}]")
        return
    if not entries:
        print("(this thread has no messages yet)")
        return
    print()
    # `links` is the TUI's -- a ctrl+click target for a truncated URL
    # (batch 65) -- and `_call` is §47's, the id of the spawn that made
    # this line, which the TUI turns into an openable run. This shell
    # prints, so it drops both.
    # Every row here is text somebody else wrote -- the model, a tool,
    # or a wake the harness composed around a tool's result -- replayed
    # into a terminal, which is `core/ansi.for_display`'s whole subject
    # (batch 152). Silent, because a replay decides nothing.
    for role, text, _links, _call in entries:
        _print_entry(role, text)
    noun = "entry" if len(entries) == 1 else "entries"
    print(f"--- end of {len(entries)} replayed {noun} ---")


def _print_entry(role: str, text: str) -> None:
    """One display entry, labelled the way this shell labels it.

    Shared by a replay and a live turn (ROADMAP_v3 §86, A81), so the two
    cannot come to label one entry two ways.
    """
    text = ansi.for_display(text)
    if role == "user":
        print(f"You: {text}")
    elif role == "assistant":
        print(f"\nAgent: {text}\n")
    elif role == "thinking":
        print(f"\nThinking: {text}")
    elif role == "wake":
        # ROADMAP_v3 §49 (SS5): written by the harness, not the person,
        # so it does not take the "You:" label the TUI also withholds.
        print(f"Harness: {text}")
    else:
        print(f"     {text}")


class _LiveTurn:
    """Prints a chat or wake turn while it runs, one model step at a time
    (ROADMAP_v3 §86, A81; #225).

    Before this the CLI drained a turn and printed its notices and its
    final answer, while a replay of the same thread showed the reasoning
    and a line per tool call. One run looked different depending on
    whether its thread had been closed, which is what `core/replay.py`
    exists to prevent.

    A STEP IS PRINTED WHEN IT FINISHES, never while it streams: at its
    first tool call, or at `finish` for the last one. The loop announces a
    step's tool calls only after the step is complete and saved, and a
    `retract` arrives only while it streams, so this printer never has to
    take anything back. It drops what it was holding. And no answer is
    printed in pieces, so the line a Ctrl+C prints never lands inside one.

    WHAT a step prints is `core.replay.step_entries`, the replay's own
    function. The one difference is where an intermediate step's text
    comes from: the event that ends it carries no response, so its
    reasoning and text are what streamed. The last step is read from the
    response itself, so the answer never depends on a provider having
    streamed it.

    Notices print when they arrive, which is when they happened. The ones
    a response also carries print at `finish` only if they never arrived
    live, so each prints once. That includes `todo_write`'s one-line
    summary, whose docstring says it is "for the CLI, which has no panel".
    The CLI could not show it until now, because it drained the event
    that carries it.
    """

    def __init__(self):
        self._reasoning: list[str] = []
        self._text: list[str] = []
        self._announced: set = set()
        # The notices themselves rather than their ids: a tool's notice
        # is popped out of its result and referenced by nothing else, so
        # its id could be reused by a later one.
        self._noticed: list = []
        # ROADMAP_v3 §95 (RO5). The turn's last step already printed, ahead
        # of the notice saying it ended the turn; `finish` then has only
        # the notices left to print.
        self._final_printed = False

    def __call__(self, event) -> None:
        try:
            self._draw(event)
        except Exception:  # noqa: BLE001 -- display must not end a turn
            # An exception here would propagate out of the generator the
            # loop is running, abandoning the turn over a print.
            logger.exception("Could not print a live turn event")

    def _draw(self, event) -> None:
        if event.retract:
            self._reasoning.clear()
            self._text.clear()
        elif event.thinking_delta:
            self._reasoning.append(event.thinking_delta)
        elif event.token_delta:
            self._text.append(event.token_delta)
        elif event.notice:
            self._notice(event.notice)
        elif event.tool_call_start:
            call = event.tool_call_start
            self._announced.add(call.get("id"))
            self._step("".join(self._reasoning).strip(),
                       "".join(self._text), [call])

    def _step(self, reasoning: str, text: str, calls) -> None:
        self._reasoning.clear()
        self._text.clear()
        for role, line, _links, _opens in step_entries(reasoning, text,
                                                       calls):
            _print_entry(role, line)

    def _notice(self, notice) -> None:
        if any(notice is seen for seen in self._noticed):
            return
        self._noticed.append(notice)
        text = notice.get("text") if isinstance(notice, dict) else None
        kind = notice.get("kind") if isinstance(notice, dict) else None
        if kind in (HARNESS_REASONING_ONLY, REASONING_ONLY_END):
            # ROADMAP_v3 §95 (RO5). Both describe the step that just
            # FINISHED with no tool call, so nothing else will print it:
            # print it first, in the order a replay draws it. Only what
            # streamed -- a turn nobody watched has nothing held, and its
            # last step still prints at `finish`.
            reasoning = "".join(self._reasoning).strip()
            held_text = "".join(self._text)
            if reasoning or held_text:
                self._step(reasoning, held_text, [])
                self._final_printed = kind == REASONING_ONLY_END
        elif kind in (HARNESS_EMPTY_REPLY, EMPTY_REPLY_END):
            # ROADMAP_v3 §126 (NR6). The empty step drew nothing as it
            # streamed, so its line goes first, as a replay draws the row,
            # and `finish` has nothing of it left to print.
            self._reasoning.clear()
            self._text.clear()
            _print_entry("system", EMPTY_REPLY_LINE)
            self._final_printed = kind == EMPTY_REPLY_END
        if not text:
            return
        if kind in (HARNESS_REASONING_ONLY, HARNESS_EMPTY_REPLY):
            # The first line of the row the harness wrote, which a replay
            # prints in this role.
            _print_entry("wake", text)
        else:
            print(f"— {ansi.for_display(text)} —")

    def finish(self, response) -> None:
        """The turn's last step, from the response the turn returned.

        Called by the shell rather than by the loop's terminal event, so a
        turn that was never observed still prints its answer.
        """
        for notice in getattr(response, "notices", ()):
            self._notice(notice)
        calls = [{"id": c.id, "name": c.name, "input": c.input}
                 for c in getattr(response, "tool_calls", None) or ()]
        if self._final_printed or any(c["id"] in self._announced
                                      for c in calls):
            # This step's reasoning and text printed with its first tool
            # line: the turn ran out of steps or was stopped between its
            # tool calls, after the step itself had finished. Or, since
            # §95, ahead of the notice that its reasoning-only reply ended
            # the turn.
            reasoning, text = "", ""
        else:
            reasoning = reasoning_text(getattr(response, "thinking", None))
            text = response.text
        self._step(reasoning, text,
                   [c for c in calls if c["id"] not in self._announced])


TURN_STOP_CONFIRM_S = 2.0
"""How long the first Ctrl+C during a turn waits for a second (§86, A81).

The TUI's `QUIT_CONFIRM_S`, and held equal to it by a test: one gesture,
one window, in both shells. Not imported from there because `tui.app`
imports Textual, which a CLI run never otherwise loads."""


class _SecondPress:
    """A SIGINT handler that acts on the SECOND press inside the window
    (ROADMAP_v3 §86, A81; #244).

    The first press changes nothing and says what a second would do. A
    second within `TURN_STOP_CONFIRM_S` acts, once, and every press after
    that is ignored. A press after the window closes arms it again. This
    is the TUI's two-press quit, without its copy check, which the CLI
    cannot port because the selection belongs to the terminal.

    It exists because CN10 made the FIRST press stop the turn, and a press
    aimed at copying, or a stray one, cost a model turn. A21 refused one
    press in the session wait for that reason. Here the same rule covers
    both places a turn runs, the user's own and a wake.

    `__name__` is set because a signal handler is usually a function, and
    whoever inspects `signal.getsignal` should still see which one is
    installed.
    """

    def __init__(self, name: str, armed: str, act):
        self.__name__ = name
        self._armed = armed
        self._act = act
        self._armed_at = None
        self._acted = False

    def __call__(self, _signum, _frame) -> None:
        if self._acted:
            return
        now = time.monotonic()
        if (self._armed_at is not None
                and now - self._armed_at <= TURN_STOP_CONFIRM_S):
            self._acted = True
            self._act()
            return
        self._armed_at = now
        print(f"\n[{self._armed}]", flush=True)


def _again_within() -> str:
    """'Ctrl+C again within 2s', from the constant rather than a copy."""
    return f"Ctrl+C again within {TURN_STOP_CONFIRM_S:g}s"



def _stage_preset(name: str) -> tuple:
    """`--preset NAME` (ROADMAP_v3 §141, CP3, CP9), up to the write. Work out
    the file the preset makes, make this process run on it, and return
    `(proposal, fields)`: what `config_edit.commit` writes once nothing can
    refuse the launch any more, and the posture fields for
    `posture.apply_cli`.

    THROUGH `/config`'s OWN ROUTE. `config_edit.propose` places the
    preset's value in every key it covers beside the `preset:` line and
    validates the whole document as bytes; `commit` writes it only if the
    file still holds what it was built from. So the file says what the
    launch runs, and later launches keep it.

    IN TWO STEPS, because the refusals in between read the posture the
    preset sets -- which backend is on, whether the workspace is allowed --
    and a launch that one of them refuses writes nothing.

    THIS PROCESS BOUND config.yaml AT IMPORT. Every key a preset
    covers is read through one of two late routes: the posture, frozen only
    when `apply_cli` runs below, and `config.ToolPermissions()` /
    `config.ToolApprovals()`, built per check. So rebinding those keys on
    `config`, rebuilding the two tables and folding the posture in here
    reaches every reader -- and nothing has read any of them yet, which the
    posture's own ordering guard checks rather than this comment asserting.

    Raises `ValueError` and `OSError`, having changed nothing.
    """
    proposal = config_edit.propose(config_schema.PRESET_KEY, name)
    fresh = config_schema.stage(proposal.text)
    published = config_schema.as_module_namespace(fresh)
    for key in (config_schema.PRESET_KEY, *config_schema.PRESET_SCALARS):
        for constant in config_schema.constant_names(key):
            setattr(config, constant, published[constant])
    config.ToolPermissions, config.ToolApprovals = \
        config_schema.rebuild_tool_tables()
    return proposal, posture.config_fields()


def _preset_not_written(name: str, exc: Exception) -> int:
    """Refuse the launch rather than run under a preset the file does not
    hold: the owner's write-through means the file says what runs, and
    nothing has started yet."""
    logger.error("--preset %s could not be written: %s", name, exc)
    print(f"[error] --preset {name} could not be written to config.yaml "
          f"({exc}). Nothing was changed, and nothing was started.",
          file=sys.stderr)
    return 2


def _announce_posture() -> None:
    """Say, at every launch, which shipped protections are off (§40 UN3).

    Two sinks because they reach different people. The WARNING goes to
    app.log and, on the CLI, to stderr through the root handler -- it is
    the record a bug report is triaged against. The stderr banner is for
    the human at the terminal, who may have set one of these months ago
    and forgotten, or may have inherited a config.yaml from somewhere.

    Silent when the posture is shipped, so this costs nothing in the case
    that needs nothing said. That is also why it reads `unsafe_reasons()`
    rather than testing the flags here: three surfaces describing one
    state in three slightly different ways is how a user ends up
    trusting whichever is wrong, and §37 F4 already made this argument
    for the per-server auto-approve warning.
    """
    reasons = posture.current().unsafe_reasons()
    if not reasons:
        return
    print("", file=sys.stderr)
    print("  !! REDUCED SECURITY POSTURE -- set in config.yaml", file=sys.stderr)
    for _label, detail in reasons:
        logger.warning("Reduced security posture: %s", detail)
        print(f"   - {detail}", file=sys.stderr)
    print("", file=sys.stderr)


# ROADMAP_v3 §49 (SS2, SS5, SS6, SS19). The CLI's half of background
# sessions. D12 keeps this shell a permanent fallback, so waiting on a
# session, running the turn its result starts, stopping one and confirming
# a quit all have to work here and not only in the TUI -- a session the CLI
# could start and never report would be exactly the wired-up-but-invisible
# gap D12 exists to prevent.
sessions = shell_sessions.sessions
"""The process's one session manager, bound once at import.

A module-level name rather than a lookup per call, because in production it
is a singleton that never changes. The consequence, named rather than
discovered: a test that replaces the manager has to patch THIS name as well
as `core.shell_sessions.sessions`.
"""


def _ssh_target_line() -> str:
    """The `[ssh]` launch line naming where SSH commands go (ROADMAP_v3
    §149, ST8), or "" while the backend is off. The sentence is
    `sandbox.ssh_target_status`'s, which the TUI's sidebar line reads too."""
    from security.sandbox import ssh_target_status

    _label, detail = ssh_target_status()
    return f"[ssh] {detail}" if detail else ""


def _import_retired_ssh_keys() -> list:
    """The launch lines for the SSH keys an older `config.yaml` held
    (ROADMAP_v3 §149, ST9 and ST14): the import, when they name a host and
    no target is saved, or the sentence saying they are not read. Empty when
    there is none, which is every launch but the first after such an update.

    `config.yaml` has no place for them any more, so they come from what the
    update kept aside (`config_update.carried_ssh`), or from a file somebody
    typed them into. Whether a secrets store exists decides what the imported
    target records about its secrets (ST13): a locked store cannot say.
    """
    import config_moves
    import ssh_targets
    from security import secrets

    typed = config_schema.moved_names().ssh
    values = {**config_update.carried_ssh(), **typed}
    if not values:
        return []

    def clear(names: list) -> None:
        if typed:
            config_edit.drop_retired(names)
        config_update.forget_carried_ssh()

    lines = ssh_targets.import_retired_keys(
        {**config_moves.RETIRED_SSH, **values}, config_moves.RETIRED_SSH,
        secrets_exist=secrets.exists(), clear=clear)
    if not typed and not ssh_targets.load().unreadable:
        # Said once. The file they came from is kept beside them.
        config_update.forget_carried_ssh()
    for line in lines:
        logger.info("%s", line)
    return lines


def _moved_name_lines() -> list:
    """The launch lines for settings that `config.yaml` still has under an
    old name (ROADMAP_v4 §177, CV23, CV24). They were read as what they are
    now, and the file is as it was."""
    moved = config_schema.moved_names()
    renamed = [f"{old} is {new} now" for old, new in moved.names
               if new and new != old]
    lines = [f"[config] config.yaml still uses old names: "
             f"{'; '.join(renamed)}. They were read under the new ones."
             ] if renamed else []
    return lines + [f"[config] {note}" for note in moved.notes]


def _quit_confirmed() -> bool:
    """SS6: quitting with sessions still running confirms first.

    They are killed on the way out and their output is not kept, so leaving
    is a decision rather than a default. NOBODY TO ASK COUNTS AS YES --
    Ctrl+D, a piped run, a closed terminal -- because a harness that cannot
    be exited is the worse failure, and `ask` returns None on exactly those.
    """
    live = len(sessions.live_rows())
    if not live:
        return True
    answer = _stdin_reader().ask(
        f"{live} background session(s) are still running and will be "
        f"stopped. Quit? [y/N]: ")
    return answer is None or answer.strip().lower().startswith("y")


def _deliver_held(thread_id) -> None:
    """Results held for the user's next message (SS2, SS19).

    Written into the thread as a harness row BEFORE the turn that answers
    the message, so the model reads them beside what the user just typed
    rather than as a turn of their own -- which is the whole point of
    holding them: a kill the user made is not worth a model call on its own.
    """
    from core.memory import append_harness_row
    from core.session_wake import build_held

    held = sessions.take_held(thread_id)
    if not held:
        return
    text, record = build_held(held)
    append_harness_row(thread_id, text, record)
    print(f"— {ansi.for_display(text.splitlines()[0])} —")


class _WaitEnd:
    """How `_await_sessions` ended (ROADMAP_v3 §49, SS2 as amended in batch
    265), which `run_chat` needs to know to carry on.

    `line` is what the user sent while it waited, which `run_chat` runs
    exactly as if it had been typed at the prompt; `resume` is the same
    wait, to go back to once a COMMAND sent that way has run (a message
    ends in a wait of its own). `prompt_open` says "You: " is already on
    screen with nothing typed after it, so the next read prints none.
    """

    __slots__ = ("line", "resume", "prompt_open")

    def __init__(self, line=None, resume=None, prompt_open=False):
        self.line = line
        self.resume = resume
        self.prompt_open = prompt_open


#: How often the CLI's session wait looks for a typed line, in seconds
#: (batch 265). A message takes at most this long to be picked up, and a
#: session's result at most this long longer to wake than it used to.
_WAIT_POLL_S = 0.2


def _await_sessions(thread_id, *, model, provider_name, effort,
                    authorization, turn=None,
                    active_skills=()) -> _WaitEnd:
    """Between turns, wait on this conversation's live sessions and run a
    wake turn for each batch (SS2, SS5).

    THE PROMPT IS OPEN WHILE IT WAITS (batch 265, SS2 as amended, the
    owner's choice). A line typed here ends the wait with the sessions
    still running and goes back to `run_chat`, which runs it as it runs
    one typed at the prompt -- a message gets a turn of its own, whose
    own wait is where what landed meanwhile wakes. A line typed while a
    wake turn runs is type-ahead, read once the turn has finished, as it
    is during the user's own turn. A line and a result arriving together
    go message first: the batch is put back. At the end of stdin -- a
    piped run -- the wait carries on without reading, as it always did.

    Ctrl+C here stops the SESSIONS and returns to the prompt: the interrupt
    is aimed at what is running, not at the conversation. Their results are
    then held for the next message (SS19), so nothing is printed about them
    beyond the count.

    THAT SENTENCE OUTLIVED ITS PREMISE, and ROADMAP_v3 §64's A21 is the
    answer. Once SS5 made a wake a full model TURN with tool dispatch, "what
    is running" during one IS the conversation -- `wake_conversation`'s own
    docstring says "it IS that run continuing" -- and the per-turn SIGINT
    handler CN10 installs is restored in `run_chat`'s `finally` before this
    function is ever called. So the default handler was live here, and a
    Ctrl+C during a wake raised `KeyboardInterrupt` from wherever it landed:
    `_run`'s frame catches `Exception`, not `BaseException`, so it passed
    straight through, and if it landed between the `tool_use` D20 has
    already persisted and the `tool_result` that pairs with it, the thread
    was left unresumable -- the very damage CN10 exists to prevent, in the
    one place CN10 did not reach.

    THE KEY STILL MEANS WHAT THE BANNER SAYS. It is not bound to stopping
    the turn, deliberately: a press aimed at copying or pasting must not be
    able to end a model turn, which is the measurement behind the TUI's
    batch-57 rule ("ctrl+c copies when there is something to copy, and
    starts a quit when there is not"). What changed is only the mechanism --
    for the duration of each wake turn a handler of this function's own
    DEFERS the interrupt: the sessions stop once the turn has finished and
    written the rows it owes, which is CN10's own "the current step finishes
    first" pointed at the sessions instead of the turn. Since ROADMAP_v3
    §86 (A81) that handler acts only on a second press inside
    `TURN_STOP_CONFIRM_S`, as the user's own turn does, and a wake turn
    prints its steps live as the user's own turn does.

    The wake turn carries the run's own `authorization`, because it is that
    run continuing -- without it every gated call inside a wake would be
    denied for a reason about the harness rather than the request. For the
    same reason it carries the turn's agent (`turn`, `core.loop.AgentTurn`)
    and the session's active skills (ROADMAP_v3 §89): a wake under a
    different prompt from the turn it continues is a different agent
    answering.
    """
    from core.session_wake import build_wake

    if thread_id is None:
        return _WaitEnd()
    as_agent = ({} if turn is None else {
        "context": turn.context, "system_prompt": turn.system_prompt,
        "max_steps": turn.max_steps})

    def _again():
        # The same wait re-entered. `run_chat` resumes it inside the line's
        # `counting()`, so its wakes are this thread's calls (§97 UF9).
        return _await_sessions(
            thread_id, model=model, provider_name=provider_name,
            effort=effort, authorization=authorization, turn=turn,
            active_skills=active_skills)

    reader = _stdin_reader()
    # Batch 265. `reading` goes False for good at the end of stdin, and
    # `prompted` is whether "You: " is on screen waiting for a line.
    reading = [True]
    prompted = [False]

    def _typed(timeout):
        """The line sent, "" for Enter on nothing, or None."""
        if not reading[0]:
            return None
        try:
            line = reader.poll(timeout)
        except EOFError:
            reading[0] = False
            if prompted[0]:
                print()
                prompted[0] = False
            return None
        return None if line is None else line.strip()

    def _close_prompt():
        if prompted[0]:
            print()
            prompted[0] = False

    announced = False
    # §64 A21. Set by the handler below instead of an unwind; read after the
    # wake turn has finished. A list rather than a `nonlocal` because the
    # handler is a closure over this frame either way and a one-element list
    # cannot be rebound by accident.
    interrupted = []

    def _stop_sessions_after_this_turn():
        # Installed only while a wake turn runs, and restored in a
        # `finally`, so Ctrl+C while merely WAITING still takes the
        # `except KeyboardInterrupt` below -- there is no turn to protect
        # there, and nothing to defer for. `signal.signal` is main-thread
        # only, which is where the CLI's chat loop and therefore this runs.
        #
        # §86 (A81): the SECOND press inside the window, so a stray one
        # during a wake turn costs nothing, as it costs nothing during the
        # user's own.
        interrupted.append(True)
        print("\n[stopping the background sessions - this turn "
              "finishes first]", flush=True)

    try:
        while True:
            # `waited_on`, not `live_for` (batch 265): an interactive shell
            # is not waited on (SS25), and counting one spun this loop for
            # as long as it stayed open, `wait_for_wake` answering None at
            # once each time.
            live = sessions.waited_on(thread_id)
            if not live and not sessions.pending(thread_id):
                return _WaitEnd(prompt_open=prompted[0])
            if not announced:
                print(f"[waiting on {live} background session(s) — type "
                      f"a message to send it now; Ctrl+C stops them]")
                announced = True
            if reading[0] and not prompted[0]:
                print("You: ", end="", flush=True)
                prompted[0] = True
            line = _typed(_WAIT_POLL_S)
            if line:
                prompted[0] = False
                return _WaitEnd(line=line, resume=_again)
            if line == "":
                # Enter on nothing, which the prompt answers with itself.
                prompted[0] = False
                continue
            batch = sessions.wait_for_wake(
                thread_id, timeout=_WAIT_POLL_S if reading[0] else 1.0)
            if batch is None:
                if sessions.suspended(thread_id):
                    _close_prompt()
                    print("[no further automatic replies until you say "
                          "something — results will arrive with your next "
                          "message]")
                    return _WaitEnd()
                continue
            line = _typed(0)
            if line:
                # The owner's rule: a message and a result arriving
                # together go message first.
                sessions.put_back(thread_id, batch)
                prompted[0] = False
                return _WaitEnd(line=line, resume=_again)
            if line == "":
                prompted[0] = False
            _close_prompt()
            text, record = build_wake(batch)
            previous_sigint = signal.signal(signal.SIGINT, _SecondPress(
                "_stop_sessions_after_this_turn",
                f"{_again_within()} stops the background sessions once "
                f"this turn finishes",
                _stop_sessions_after_this_turn))
            live = _LiveTurn()
            try:
                # A wake turn may start sessions of its own, and something
                # is still here to report them: this loop.
                with shell_sessions.consuming():
                    response = RunAgentLoop.wake_conversation(
                        thread_id=thread_id, text=text, harness=record,
                        model=model, provider_name=provider_name,
                        effort=effort, authorization=authorization,
                        observe=live, active_skills=active_skills,
                        **as_agent)
            except Exception as e:
                logger.exception("Wake turn failed")
                print(f"\n[Error: {ansi.for_display(e)}]")
                return _WaitEnd()
            finally:
                # Before anything else can be printed or read, and on the
                # error path too: outside a wake turn the interrupt belongs
                # to the sessions and takes the handler below.
                signal.signal(signal.SIGINT, previous_sigint)
            live.finish(response)
            if interrupted:
                # The turn finished and wrote its rows; now the key does
                # what it said. Returning to the prompt rather than waiting
                # on the next batch, because the press was a request to
                # stop waiting -- SS19 holds whatever arrives after this
                # for the next message either way.
                killed = sessions.kill_owned(thread_id,
                                             shell_sessions.KILL_USER)
                print(f"\n[stopped {len(killed)} background session(s)]")
                return _WaitEnd()
    except KeyboardInterrupt:
        killed = sessions.kill_owned(thread_id, shell_sessions.KILL_USER)
        print(f"\n[stopped {len(killed)} background session(s)]")
        return _WaitEnd()


def _close_sessions() -> None:
    """Kill every live session on the way out and record what became of
    them (SS6), then sweep any container this process left behind.

    Contained on both halves: this runs while the process is already
    leaving, and a failure to tidy up must not replace whatever the user
    was actually told.
    """
    from core.session_wake import record_killed_at_quit
    from security.sandbox import kill_labelled_containers

    try:
        closed = sessions.close()
        if closed:
            record_killed_at_quit(closed)
    except Exception:              # noqa: BLE001 -- on the way out
        logger.exception("Could not close background sessions cleanly")
    try:
        kill_labelled_containers()
    except Exception:              # noqa: BLE001 -- on the way out
        logger.exception("Could not clean up this process's containers")


def run_chat(
    thread_id: UUID | None,
    provider_name: str,
    model: str,
    first_message: str | None = None,
    effort: str | None = None,
    *,
    provider_origin: str = "",
    model_origin: str = "",
    effort_origin: str = "",
    usage_sink=None,
) -> None:
    """Interactive chat loop. If first_message is given (positional arg
    in chat mode), it's sent as the first user turn before dropping into
    the interactive loop.

    Batch 25 (#139): `effort` is the resolved level (resolve_effort). It
    rides every run_agent_conversation call and is printed in the header,
    because a setting that shapes every answer should be visible where the
    provider and model are.

    ROADMAP_v3 §89 (#8): a line starting with `/` is a COMMAND, run by
    `cli_commands.run_command` against the catalog both shells bind to,
    and never sent to the model -- the TUI's rule since §16. What the
    commands can change between turns (the thread, the model, the effort,
    the active agent and skills) is held on one `ChatSession`, which every
    turn reads."""
    session = ChatSession(
        provider_name, model, effort=effort, thread_id=thread_id,
        # §21b M16. Built once for the session rather than per turn: the
        # provider wraps the single _stdin_reader, and building one per
        # turn would be a new object round the same reader for no gain.
        # None on a non-tty, which keeps a piped run headless exactly as
        # before.
        authorization=build_chat_authorization(),
        # What cli_commands needs from this module, handed over rather
        # than imported: this file runs as __main__ (see its docstring).
        ask=lambda prompt: _stdin_reader().readline(prompt),
        ask_masked=lambda prompt: _stdin_reader().readline_masked(prompt),
        replay=_print_replay, show=_print_entry,
        provider_origin=provider_origin,
        model_origin=model_origin,
        effort_origin=effort_origin)
    if usage_sink is not None:
        # --usage-json: main writes this session's ledger however the
        # loop below ends.
        usage_sink.attach(session)

    print("Venastine Research Harness — chat mode.")
    print(f"Provider: {provider_name} | Model: {model} | "
          f"Effort: {effort or 'auto'}")
    # ROADMAP_v3 §57 (SM10). A remembered submodel puts this shell's spawned
    # subagents on a model no flag or config file names, so it is said
    # where the session's own pair is.
    from core import connect

    submodel = connect.submodel_label()
    if submodel:
        print(f"Subagents: {submodel} (remembered; /submodel off clears it)")
    second = connect.fallback_line()
    if second:
        print(second)
    if session.thread_id:
        print(f"Resuming thread: {session.thread_id}")
        # §27 AC4/T5. --thread had the same gap as the TUI picker: the
        # history loaded and nothing showed it, so a resumed conversation
        # was indistinguishable from a new one until the model answered
        # with context the user could not see. D12 makes the CLI a
        # permanent fallback, so it replays too rather than this being a
        # TUI feature.
        _print_replay(session.thread_id)
    else:
        print("Starting a new conversation thread.")
    # ROADMAP_v3 §61 (CN10). The key did only one thing before and now
    # does two, so the banner says which is which. A control whose
    # meaning depends on state and does not announce it is the thing
    # this project keeps closing. "Twice" since §86 (A81), and the
    # commands named since §89, which is how a reader learns they exist.
    print("Ctrl+C twice stops the current turn; Ctrl+C or Ctrl+D at the "
          "prompt exits. /help lists commands.\n")

    # Batch 265 (SS2 as amended). How the last session wait ended: a line
    # the user sent while it waited runs below exactly as one typed at the
    # prompt would, and a COMMAND sent that way goes back to the wait it
    # interrupted (a message ends in a wait of its own).
    waited = _WaitEnd()
    while True:
        from_wait = None
        if first_message is not None:
            user_input = first_message
            first_message = None
        elif waited.line is not None:
            from_wait, user_input = waited, waited.line
        else:
            # "You: " is already on screen when the wait ended with it
            # open, and printing a second would put two on one line.
            prompt = "" if waited.prompt_open else "You: "
            waited = _WaitEnd()
            try:
                # §29 (N1). Audit #100: this was input(), a SECOND reader
                # on the stdin the approval pump already owns, so from the
                # first gated call onwards the pump took this line and
                # input() blocked forever. EOFError still arrives here --
                # readline() raises it on Ctrl+D exactly as input() did.
                user_input = _stdin_reader().readline(prompt).strip()
            except (KeyboardInterrupt, EOFError):
                # ROADMAP_v3 §49 (SS6). Quitting with sessions still
                # running confirms first -- they are killed on the way out
                # and their output is not kept, so leaving is a decision.
                # Nobody to ask (Ctrl+D, a piped run) counts as yes: a
                # harness that cannot be exited is the worse failure.
                if not _quit_confirmed():
                    continue
                print("\nExiting.")
                break
        waited = _WaitEnd()

        if not user_input:
            continue

        # ROADMAP_v3 §97 (UF9). Everything this line causes -- a
        # command's summary, the turn, its wake turns, a resumed wait --
        # is counted for /usage against the thread it ran on.
        with session.counting():
            agent = session.active_agent
            one_shot = False
            if user_input.startswith("/"):
                # `waiting`: the commands the TUI refuses while a turn's
                # sessions run are refused here too, when this one was sent
                # during the wait (SS2 as amended, the owner's choice).
                run_command(session, user_input, waiting=from_wait is not None)
                if session.quit_requested:
                    # /quit takes Ctrl+D's route, confirmation and all.
                    session.quit_requested = False
                    if _quit_confirmed():
                        print("Exiting.")
                        break
                    if from_wait is not None:
                        waited = from_wait.resume()
                    continue
                if session.one_shot is None:
                    if from_wait is not None:
                        waited = from_wait.resume()
                    continue
                # /grill-me: one turn in this thread under that agent's prompt,
                # run like a typed message so it prints live and stops the same
                # way (§18; the TUI's run_one_shot).
                agent, session.one_shot = session.one_shot, None
                user_input, one_shot = GRILL_ME_TASK, True

            waited = _chat_turn(session, user_input, agent, one_shot=one_shot)


def _chat_turn(session: ChatSession, user_input: str, agent,
               one_shot: bool = False) -> _WaitEnd:
    """One turn of `run_chat`'s conversation, and the wake turns after it,
    with the waiting line running for all of it (ROADMAP_v3 §102, MW3).

    A chat turn whose call is silent printed nothing until it answered --
    §108's gap register said so -- because the CLI prints a step once it
    has finished. The research pass's `.. waiting 1m00s for the model`,
    read from the conversation's live record, which the loop keeps
    phase-only. `_chat_turn_steps` is the turn itself.
    """
    waiting = _ModelWait(kind=storage.THREAD_KIND_CHAT)
    waiting.start()
    try:
        return _chat_turn_steps(session, user_input, agent, one_shot)
    finally:
        waiting.stop()


def _chat_turn_steps(session: ChatSession, user_input: str, agent,
                     one_shot: bool = False) -> _WaitEnd:
    """One turn of `run_chat`'s conversation, and the wake turns after it.

    Returns how the wait after it ended (`_WaitEnd`), since batch 265 a
    line the user sent during it among other things.

    `agent` is the session's active agent, or /grill-me's for its one turn
    (`one_shot`). What the agent changes about the turn is
    `core.loop.agent_turn`'s to say, the function the TUI's turn calls, so
    an agent is the same agent in either shell (§89).
    """
    if session.thread_id is not None:
        # SS2/SS19: what was held because nothing was waking this
        # conversation arrives WITH the user's next message, in the
        # same thread, before the turn that answers them both.
        _deliver_held(session.thread_id)
        sessions.note_user_input(session.thread_id)

    # #68's facts, for an agent's prompt only: with no agent the loop
    # builds the default prompt and reads them itself.
    callable_only, granted = (advertisement_facts(session.authorization)
                              if agent is not None else (False, None))
    turn = agent_turn(agent, session.model, session.provider_name,
                      session.active_skills, callable_only=callable_only,
                      granted=granted, one_shot=one_shot)

    # ROADMAP_v3 §61 (CN10). A HANDLER rather than an `except
    # KeyboardInterrupt`, and the difference is what the thread
    # looks like afterwards. An interrupt unwinds from wherever it
    # lands -- which can be between a `tool_use` D20 has persisted
    # and the `tool_result` that pairs with it, leaving a thread the
    # provider will refuse to continue (#42, M4). The token lets the
    # loop stop at a boundary it chose and write every row it owes.
    #
    # Installed per turn and restored in the `finally`, so Ctrl+C at
    # the prompt still exits and Ctrl+C during the session wait
    # still stops the SESSIONS.
    #
    # The aim of the key there was always right; the MECHANISM was
    # not, and batch 147 fixed that end rather than this one. Because
    # this handler is restored before `_await_sessions` is called, a
    # Ctrl+C during a WAKE turn met the default handler and unwound
    # the turn from wherever it landed -- so `_await_sessions` now
    # installs a handler of its own for the duration of each wake,
    # which defers the interrupt instead of raising it. See §64 A21.
    #
    # `signal.signal` is main-thread only, which is where this runs.
    # Since §86 the turn prints while it runs, but a step at a time and
    # only once it has finished, so the line below lands between
    # printed steps and never inside a streaming answer.
    #
    # §86 (A81, #244): the SECOND press inside TURN_STOP_CONFIRM_S. CN10
    # made the first press stop the turn, and a stray press or one
    # aimed at copying cost a model turn -- A21's reason, applied to
    # the binding A21 left alone.
    cancel = CancelToken()

    def _stop_this_turn(_token=cancel):
        if _token.cancel():
            print("\n[stopping — the current step finishes first]",
                  flush=True)

    previous_sigint = signal.signal(signal.SIGINT, _SecondPress(
        "_stop_this_turn", f"{_again_within()} stops this turn",
        _stop_this_turn))
    live = _LiveTurn()
    try:
        # SS17. The CLI chat turn is a wake consumer: a session started
        # here is reported by the loop below, which is what makes
        # starting one allowed at all.
        with shell_sessions.consuming():
            response = RunAgentLoop.run_agent_conversation(
                user_goal=user_input,
                model=turn.model,
                provider_name=turn.provider_name,
                max_steps=turn.max_steps,
                thread_id=session.thread_id,
                context=turn.context,
                system_prompt=turn.system_prompt,
                active_skills=session.active_skills,
                authorization=session.authorization,
                effort=session.effort,
                cancel=cancel,
                observe=live,
            )
    except Exception as e:
        logger.exception("Chat turn failed")
        print(f"\n[Error: {ansi.for_display(e)}]")
        return _WaitEnd()
    finally:
        signal.signal(signal.SIGINT, previous_sigint)

    session.thread_id = response.thread_id

    # ROADMAP_v2 §21's "no silent compaction, ever": a notice printed
    # live when it happened, and one that never arrived live is printed
    # here, before the answer. §86 (A81): the turn's last step, the
    # answer included, read from the response it returned.
    live.finish(response)
    trailer = False
    if response.stop_reason != "complete":
        # #4: name the figures, not just the reason. A user who sees
        # "token_budget_exceeded" reads it as a size problem -- the
        # exact misreading item 9 recorded -- so the line now says
        # what actually happened (spend this turn) alongside the
        # thread's real size (the provider's own last count). Rare
        # path, so a storage read for the ctx figure costs nothing.
        billed = getattr(response, "turn_billed_tokens", None)
        ctx, estimated = 0, False
        if session.thread_id:
            row = storage.get_thread(session.thread_id) or {}
            extra = row.get("extra_data") or {}
            ctx = int(extra.get("last_input_tokens") or 0)
            # ROADMAP_v3 §128 (CX1): a figure no call has measured says so.
            estimated = bool(extra.get(INPUT_ESTIMATED))
        figures = (f" — billed {billed:,} this turn · ctx ~{ctx:,}"
                   f"{' (estimated)' if estimated else ''}"
                   if billed is not None else "")
        # ROADMAP_v3 §61 (CN5). An empty usage dict means the loop
        # synthesised this response because the stream was cut, so
        # the step that was interrupted reported no usage at all and
        # `billed` is short by it. Stated, because a figure that is
        # quietly incomplete is worse than one that admits it.
        if response.stop_reason == "cancelled" and not response.usage:
            figures += " (the stopped step is not counted)"
        # ROADMAP_v3 §104 (OC7): a cut reply names the ceiling it reached
        # before the turn's figures, which are a different ceiling's.
        print(f"[stopped early: {ansi.for_display(response.stop_reason)}"
              f"{ansi.for_display(stop_note(response.stop_reason, getattr(response, 'ceiling', None), getattr(response, 'refusal', None)))}"
              f"{figures}]")
        trailer = True
    # After the answer rather than above it, since §86: above, it
    # would split a turn's printed steps from its last one.
    if not session.printed_thread_id and session.thread_id:
        print(f"[thread: {session.thread_id}]")
        session.printed_thread_id = True
        trailer = True
    if trailer:
        # The answer's own line ends in a blank one; a trailer gets
        # one of its own before the prompt.
        print()

    # SS2/SS5. The turn is over, but this conversation may not be: a
    # session it started reports later, and that report starts a turn
    # of its own -- under the same agent, prompt and skills, because it
    # IS this turn continuing. Since batch 265 the user can type while it
    # waits (SS2 as amended): a line sent then comes back from here.
    return _await_sessions(
        session.thread_id, model=turn.model,
        provider_name=turn.provider_name, effort=session.effort,
        authorization=session.authorization, turn=turn,
        active_skills=session.active_skills)


def build_research_authorization(grant_spec, attended: bool = False):
    """Turn --grant/--grant-tools/--attended into a RunAuthorization.

    ROADMAP_v2 §25. Lives here rather than in the orchestrator because it
    is a SHELL concern -- knowing how to reach the human is exactly what
    distinguishes main.py from tui/app.py, and the pipeline is deliberately
    ignorant of both. The policy about what may be offered is shared
    (core/reasoning/authorization.py), so the CLI and the TUI cannot drift
    into presenting different sets.

    Returns None when nothing was granted, which keeps the whole feature
    absent from every run that did not ask for it.
    """
    from core.approval import GrantBudget, RunAuthorization
    from core.reasoning.authorization import (
        NOTHING_TO_GRANT,
        GrantSpecError,
        candidates,
        parse_grant_spec,
    )

    if grant_spec is None and not attended:
        return None

    provider = build_attended_provider() if attended else None
    offered = candidates()
    if not offered:
        # Attended mode is still worth building: `candidates()` lists only
        # what is GRANTABLE, and a provider can answer for the per-call
        # tools a grant could never cover.
        #
        # #106: the TUI collapsed the two axes here and said something
        # false while doing it. The message is now one shared constant so
        # they cannot say different things about the same empty answer --
        # the module already kept them from offering different SETS.
        if grant_spec is not None:
            print(f"[grant] {NOTHING_TO_GRANT}", file=sys.stderr)
        return _attended_only(provider)

    if grant_spec is None:
        return _attended_only(provider)

    if grant_spec is GRANT_PICKER:
        if not _stdin_is_terminal():
            # Same shape as the trust prompt and the MCP confirmation: a
            # non-TTY run declines rather than hanging on input(), and says
            # what it skipped instead of proceeding as though asked.
            print("[grant] --grant-tools needs a terminal to show the "
                  "picker; pass the names explicitly to grant them in a "
                  "script. Skipping:", file=sys.stderr)
            for name, description in offered:
                print(f"  - {ansi.for_display(name)}", file=sys.stderr)
            return _attended_only(provider)
        granted = _pick_tools_to_grant(offered)
    else:
        try:
            granted = parse_grant_spec(grant_spec, offered)
        except GrantSpecError as e:
            raise SystemExit(f"--grant-tools: {e}")

    if not granted:
        if provider is None:
            print("[grant] nothing granted; approval-gated tools stay "
                  "hidden from this run.\n")
        return _attended_only(provider)

    print(f"[grant] authorised for this run only: {', '.join(sorted(granted))}")
    print(f"[grant] ceiling: {config.MAX_GRANTED_TOOL_CALLS} granted calls; "
          f"every use is recorded in granted_calls.json.")
    if provider is not None:
        # R10: the two compose. A grant covers what you do not want to be
        # asked about; everything else raises a live prompt instead of
        # being silently denied, which is strictly more useful AND
        # strictly safer than a grant alone.
        print("[grant] attended: anything not granted will be asked about "
              "as it happens.")
    print()
    return RunAuthorization(
        granted_tools=granted,
        provider=provider,
        budget=GrantBudget(config.MAX_GRANTED_TOOL_CALLS),
    )


def _attended_only(provider):
    """A bundle carrying just a provider, or None when there is no
    authorization of any kind -- which is the pre-§25 status quo."""
    from core.approval import RunAuthorization

    if provider is None:
        return None
    print("[attended] every approval-gated call will be asked about as it "
          f"happens; {config.ATTENDED_APPROVAL_TIMEOUT_S}s with no answer "
          "denies that call and the run continues.\n")
    return RunAuthorization(provider=provider)


# N2's "unset", distinct from None because None is a real answer here:
# it means "wait indefinitely". A plain
# `timeout=config.ATTENDED_APPROVAL_TIMEOUT_S` default would be evaluated
# at IMPORT, which silently defeats tests/conftest.py's
# shrink_approval_timeout -- a fixture whose docstring says "read at call
# time, so patching the module attribute is enough", and which exists so
# an unanswered prompt fails the suite instead of stalling it for ten
# minutes.
_DEFAULT_TIMEOUT = object()


def _stdin_is_terminal() -> bool:
    """Is someone at a terminal on stdin to ask? The ONE answer for every
    "can we ask here?" check in this module (ROADMAP_v3 §150, IC1).

    `isatty()` alone is wrong on Windows. The C runtime calls any
    character device a tty, and NUL is one, so `< NUL`, and Git Bash's
    `< /dev/null`, which hands a native program NUL, read as a terminal:
    a prompt was printed and end-of-input came back as its answer.
    Measured on Windows 11: a console, NUL, a pipe and a file answer
    isatty() True, True, False, False, and GetConsoleMode on the same
    handle succeeds for the console alone (NUL fails with
    ERROR_INVALID_HANDLE). So on Windows a terminal is isatty() AND a
    console mode. On POSIX isatty() is the answer: /dev/null is no tty.

    Where the console cannot be asked -- a stdin with no descriptor of
    its own, such as a wrapper or a test's stand-in -- isatty()'s answer
    stands (IC2). No real stdin reaches that case, and a secret is still
    never read there: `_echo_off` asks the console itself and refuses.
    """
    try:
        if not sys.stdin.isatty():
            return False
    except (AttributeError, ValueError):
        # No stdin at all (pythonw), or a closed one.
        return False
    try:
        fd = sys.stdin.fileno()
    except (AttributeError, OSError, ValueError):
        return True                                      # IC2
    return _is_console(fd)


def _is_console(fd: int) -> bool:
    """Windows: does `fd` name a console? Elsewhere True, because isatty()
    has already answered (see `_stdin_is_terminal`). The seam a test fakes
    a console or NUL through on any platform (ROADMAP_v3 §150, IC1)."""
    if os.name != "nt":
        return True
    try:
        import ctypes
        import ctypes.wintypes as wintypes
        import msvcrt

        handle = msvcrt.get_osfhandle(fd)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetConsoleMode.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        mode = wintypes.DWORD()
        return bool(kernel32.GetConsoleMode(handle, ctypes.byref(mode)))
    except (ImportError, AttributeError, OSError, ValueError):
        return True                                      # IC2


def _flush_console_input(handle) -> None:
    """Windows: empty a console's input buffer, then clear the edit line of
    a cooked read in progress with one Escape key (ROADMAP_v3 §88, A83).

    `_StdinReader._flush_terminal` says why both halves are needed. The
    structures are declared here, on first use, because only a Windows
    console ever reaches this.
    """
    import ctypes
    import ctypes.wintypes as wintypes

    class _Char(ctypes.Union):
        _fields_ = [("UnicodeChar", wintypes.WCHAR),
                    ("AsciiChar", ctypes.c_char)]

    class _KeyEvent(ctypes.Structure):
        _fields_ = [("bKeyDown", wintypes.BOOL),
                    ("wRepeatCount", wintypes.WORD),
                    ("wVirtualKeyCode", wintypes.WORD),
                    ("wVirtualScanCode", wintypes.WORD),
                    ("uChar", _Char),
                    ("dwControlKeyState", wintypes.DWORD)]

    class _Event(ctypes.Union):
        _fields_ = [("KeyEvent", _KeyEvent), ("_pad", ctypes.c_byte * 16)]

    class _InputRecord(ctypes.Structure):
        _fields_ = [("EventType", wintypes.WORD), ("Event", _Event)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.FlushConsoleInputBuffer.argtypes = [wintypes.HANDLE]
    kernel32.WriteConsoleInputW.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(_InputRecord), wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD)]
    kernel32.FlushConsoleInputBuffer(handle)

    key_event, vk_escape = 0x0001, 0x1B
    records = (_InputRecord * 2)()
    for record, down in zip(records, (True, False)):
        record.EventType = key_event
        record.Event.KeyEvent.bKeyDown = down
        record.Event.KeyEvent.wRepeatCount = 1
        record.Event.KeyEvent.wVirtualKeyCode = vk_escape
        record.Event.KeyEvent.uChar.UnicodeChar = "\x1b"
    written = wintypes.DWORD()
    kernel32.WriteConsoleInputW(handle, records, 2, ctypes.byref(written))


class _StdinReader:
    """The ONE reader of stdin in this process (ROADMAP_v2 §29, N1).

    input() cannot be interrupted, and spawning a reader per prompt would
    leave several threads racing for the same stdin after the first
    timeout -- whichever won would answer the wrong question. One
    long-lived daemon reader with a queue keeps that single-threaded.

    §29 (N1) finishes that argument, because it used to stop one caller
    short: **input() is a second reader too**. Audit #100 is what that
    cost. After the first approval prompt the pump is parked in
    sys.stdin.readline() forever, so it takes the next chat line and
    run_chat's input() waits for one that will never arrive -- a silent
    wedge on the default shell, indistinguishable from the model
    thinking. Every stdin read in this module now comes through here.

    TWO methods, because the two callers want different disciplines and
    the difference is a safety property rather than a preference:

        ask()       drains stale input first, and may expire.
        readline()  keeps type-ahead, and blocks.

    Stale input is dropped before each ask(): a line typed after a
    question timed out was an answer to THAT question, and letting it
    fall through would approve the next call on the strength of it.
    readline() must NOT drain, for the mirror-image reason -- a line
    typed while the model was streaming is an answer to the prompt about
    to appear, which the terminal line-buffers and input() returned
    immediately. A `drain=` flag would put that safety rule one keyword
    argument away from being switched off at an approval prompt, which
    is why these are two methods and not one.

    BATCH 121 AMENDS THE RULE TO "ONE READER AT A TIME", which is what it
    always meant. N1 is scoped to this MODULE, and the biggest reader of
    this process's stdin is not in it: Textual's win32.EventMonitor reads
    the same console from its own thread. A pump parked in a blocking read
    when the TUI starts therefore takes every keystroke -- the owner's
    report is a TUI that animates and accepts no input at all, mouse and
    Ctrl keys included, after the trust prompt. Measured in a console of
    its own: an EventMonitor-shaped loop saw 0 of 5 injected characters
    with the pump parked, and 5 of 5 without it.

    So the pump is no longer started for a read that needs no thread.
    readline() reads INLINE when none exists, which leaves nothing parked
    for a one-shot startup prompt, and release_terminal() is the named
    point where this process stops being stdin's reader at all. ask()
    still starts one: a deadline cannot be imposed on a read that cannot
    be abandoned, and that is the whole reason the thread exists.

    BATCH 316: readline_masked() IS A ONE-SHOT READ TOO. It has no
    deadline either, and it started a pump anyway -- harmless while it
    asked only mid-session, until ROADMAP_v3 §124 made it the provider
    store's launch prompt. A passphrase store then left the pump parked
    on the console as the TUI took it, and the owner's report is that
    shape at its partial rate: most keystrokes lost, a few arriving after
    many presses. It now reads inline when no pump exists, as readline()
    does.
    """

    # N3. The end of stdin is invisible to a queue consumer: input()
    # raised EOFError on Ctrl+D and run_chat caught it to exit, but a
    # reader blocked on a queue only sees a pump that stopped putting
    # things. So EOF is published twice -- as a sentinel, to wake anyone
    # already waiting, and as a latch, because ask()'s drain would
    # otherwise swallow the sentinel and strand the next reader forever.
    _EOF = object()

    def __init__(self):
        import queue
        self._lines = queue.Queue()
        self._thread = None
        self._eof = threading.Event()
        # Batch 121. Set once this process has handed the terminal to
        # something else, which today means Textual. Separate from _eof
        # because the reasons differ -- stdin ENDED versus stdin is no
        # longer ours to read -- even though both answers are the same.
        self._released = False
        # ROADMAP_v3 §100 (BG3). WHO MAY TAKE THE NEXT LINE. Until a
        # background subagent could ask a question, every read of this queue
        # happened on the chat's own thread, one after another, so "one
        # reader at a time" held by construction. A background child asks
        # from ITS thread while the chat's wait polls, or while the chat
        # prompt waits, and a Queue hands a line to whichever `get` is
        # waiting first -- measured, the wait took 1 answer in 100 and sent
        # it to the model as a chat message.
        #
        # So a question HOLDS THIS LOCK FROM BEFORE ITS PROMPT IS PRINTED
        # until its answer is read, and the two chat-side reads take it only
        # for one short slice at a time. A line typed after the question
        # appears can then only reach the question; a line typed before it
        # is dropped by the drain, as it always was.
        self._read_lock = threading.Lock()

    def _pump(self):
        try:
            for line in sys.stdin:
                self._lines.put(line)
        except Exception as e:
            # A stdin that cannot be READ is, to everyone waiting here, a
            # stdin that has ENDED -- and the difference has to be
            # invisible, because the `finally` below is the only thing
            # that unblocks them. Nothing needed this before §29: a dead
            # pump merely meant ask()'s deadline fired, and every read had
            # one. readline() has none (N2), so the same dead pump is a
            # permanent hang instead. Found by the suite, whose captured
            # stdin raises on the first read.
            logger.debug("stdin reader stopped: %s", e)
        finally:
            self._eof.set()
            self._lines.put(self._EOF)

    def _start(self) -> None:
        """Start the pump, unless the terminal is no longer ours.

        Batch 121: the refusal is the half that makes release_terminal()
        a handover rather than a note. Starting a pump after the TUI has
        the console is the defect itself, one call site later.
        """
        if self._released:
            return
        if self._thread is None:
            self._thread = threading.Thread(target=self._pump, daemon=True)
            self._thread.start()

    def release_terminal(self) -> bool:
        """Stop being this terminal's reader. Returns whether that is true.

        Batch 121. Called once, immediately before Textual takes the
        console. Every later read answers the way it answers a closed
        stdin, because a terminal this process no longer owns is exactly
        a stdin nobody can type at -- EOFError out of readline() and None
        out of ask(), both of which already route to a declining default.

        FALSE MEANS A PUMP IS STILL PARKED IN A READ, which cannot be
        interrupted on any platform this runs on. Nothing should produce
        that: the prompts that run before the TUI -- the trust prompt
        through readline(), the provider store's passphrase through
        readline_masked() -- start none (batch 316 for the second). It is
        reported rather than asserted because the symptom it would
        otherwise produce is a UI that animates and ignores the keyboard,
        with nothing anywhere saying why.
        """
        self._released = True
        # The latch and the sentinel, for the same reason N3 published
        # both: anyone already waiting on the queue has to be woken, and
        # ask()'s drain would swallow a lone sentinel.
        self._eof.set()
        self._lines.put(self._EOF)
        thread = self._thread
        return thread is None or not thread.is_alive()

    def _ended(self) -> bool:
        """stdin is closed AND nothing typed before it closed is left."""
        return self._eof.is_set() and self._lines.empty()

    @staticmethod
    def _flush_terminal() -> None:
        """Discard what was typed at a real terminal and not yet read
        (ROADMAP_v3 §88, A83; TECHNICAL_DEBT 44).

        ask()'s drain empties the QUEUE, which holds only what the pump has
        already taken. Measured in a console of its own, three things got
        past it: a line typed before the first ask() of a process, which
        the pump had not started reading yet; half a line typed before it,
        which became the front of the real answer ("sta" + "fresh"); and
        half a line typed between two questions, which the pump, parked in
        a read, was still holding unfinished. All three are input typed
        before the question was asked, and none is an answer to it.

        POSIX: `tcflush(TCIFLUSH)` discards all three, the half line in the
        line discipline included. Windows: `FlushConsoleInputBuffer`
        discards the first two, and NOT the third -- a cooked read already
        in progress holds its half line in its own edit buffer, out of the
        input buffer's reach. So one Escape key is written after the flush:
        conhost's cooked read clears its edit line on Escape, echo included,
        and with no read in progress the pump's next read clears an empty
        line, which does nothing. Measured: all three cases clean on both
        platforms, and a line typed after the prompt still answers it.

        Only a real terminal. Piped stdin is input someone wrote down on
        purpose, and flushing it would throw away a script's answers. NUL
        is no terminal either, though Windows' isatty() says it is
        (ROADMAP_v3 §150, IC1). Best effort, like the drain it sits beside:
        a failure is logged and the question is still asked.
        """
        try:
            if not _stdin_is_terminal():
                return
            fd = sys.stdin.fileno()
        except (AttributeError, OSError, ValueError):
            return
        try:
            if os.name == "nt":
                import msvcrt
                handle = msvcrt.get_osfhandle(fd)
                _flush_console_input(handle)
            else:
                import termios
                termios.tcflush(fd, termios.TCIFLUSH)
        except Exception as e:  # noqa: BLE001 -- best effort, as the drain is
            logger.debug("could not flush the terminal's input: %s", e)

    def ask(self, prompt: str, timeout: float | None = None):
        """Returns the typed line, or None if nobody answered in time.

        timeout=None waits indefinitely (N2). Whether a prompt may expire
        belongs to the CHANNEL that asked -- there has to be a run to keep
        moving for a deadline to mean anything -- rather than to the kind
        of question. See build_attended_provider.
        """
        import queue as _queue

        if self._released:
            # Batch 121. Nobody can answer a prompt at a terminal this
            # process has handed over, and None is this method's existing
            # word for that -- interaction.decode turns it into the
            # kind's declining default.
            return None
        # §100: the read lock before the flush, the drain and the prompt,
        # so the chat's own reads have let go before anything can be typed
        # in answer -- see `_read_lock` in __init__.
        with self._read_lock:
            # §88 (A83): the terminal's own buffer first, and BEFORE the
            # pump can start, so on a process's first ask() there is
            # nothing left for it to read; then the queue, for what it
            # already took.
            self._flush_terminal()
            self._start()
            while True:                      # drop anything typed too late
                try:
                    self._lines.get_nowait()
                except _queue.Empty:
                    break
            print(prompt, end="", flush=True)
            if self._ended():
                # Nobody can answer, so waiting out a 600s deadline for an
                # answer that cannot come is just a slower version of this.
                print()
                return None
            try:
                line = self._lines.get(timeout=timeout)
            except _queue.Empty:
                print()
                return None
            if line is self._EOF:
                print()
                return None
            return line

    def readline(self, prompt: str) -> str:
        """The chat prompt and the one-shot startup prompts.

        input()'s contract, on the one reader: blocks with no deadline,
        keeps whatever was typed ahead, strips the trailing newline, and
        raises EOFError on Ctrl+D so run_chat's existing handler and
        _ask's default-No path are unchanged.

        BATCH 121: READS ON THE CALLING THREAD WHEN NO PUMP EXISTS. This
        method needs no thread -- it has no deadline (N2), so there is
        nothing to abandon a blocked read FOR -- and starting one anyway
        is what left the trust prompt's pump parked in a read for the
        life of the process. The TUI then shared the console with it and
        lost every keystroke.

        Once a pump exists the queue path is taken unchanged, which is
        what keeps #100 fixed: the chat prompt must never read stdin
        directly while the approval pump owns it. So the invariant is
        "one reader at a time", and the branch is how it is kept rather
        than a special case -- the pump is authoritative the moment it
        exists, and before that there is nothing to contend with.

        Type-ahead survives the inline path for free: a line typed early
        is held by the TERMINAL's own buffer, and a read issued later
        returns it immediately. That was always what buffered it; the
        queue only ever held what the pump had already taken out.
        """
        if self._released:
            # The terminal belongs to something else now. Same answer as
            # a closed stdin, and _ask's caller already handles it.
            raise EOFError
        print(prompt, end="", flush=True)
        # NO _start() HERE, and that absence is the fix. This method has no
        # deadline (N2), so there is nothing a thread could be abandoned
        # FOR -- while starting one leaves a read parked on the terminal
        # for the life of the process. A pump that already exists is
        # authoritative, because then it IS the one reader.
        if self._thread is None:
            return self._read_inline()
        if self._ended():
            raise EOFError
        line = self._take_slices()
        if line is self._EOF:
            raise EOFError
        return line.rstrip("\r\n")

    #: How long one chat-side read holds `_read_lock` before letting a
    #: question have it (§100). Short enough that a background subagent's
    #: question appears without a visible pause.
    _READ_SLICE_S = 0.1

    def _take_slices(self):
        """The next line, read in `_READ_SLICE_S` slices under the read lock
        so a question can take the terminal between any two (§100). No
        deadline: readline() has none (N2)."""
        import queue as _queue

        while True:
            with self._read_lock:
                try:
                    return self._lines.get(timeout=self._READ_SLICE_S)
                except _queue.Empty:
                    pass

    def poll(self, timeout: float):
        """A line typed while the chat waits on background sessions, or
        None if none arrived within *timeout* (ROADMAP_v3 §49, SS2 as
        amended in batch 265). Raises EOFError once stdin has ended.

        readline()'s discipline, with ask()'s deadline: it KEEPS
        type-ahead, because a line typed during the turn that started the
        sessions is a message meant for the prompt this wait now shows,
        and it drains nothing for the same reason. It takes no prompt, as
        it is called again every fraction of a second; the wait prints the
        prompt once.

        IT STARTS THE PUMP, which readline() takes care not to do: a read
        with a deadline cannot be made on a thread that might never come
        back, which is the reason the pump exists at all. Chat mode is the
        only caller and never hands the terminal to Textual afterwards, so
        batch 121's parked-reader hazard does not reach it.
        """
        import queue as _queue

        if self._released:
            raise EOFError
        self._start()
        if self._ended():
            raise EOFError
        # §100. A question holds the read lock for as long as it is on
        # screen, and a line typed meanwhile is its answer -- so a wait that
        # cannot have the lock at once waits out its slice WITHOUT reading,
        # and says nothing arrived.
        if not self._read_lock.acquire(blocking=False):
            if timeout:
                time.sleep(timeout)
            return None
        try:
            line = self._lines.get(timeout=timeout)
        except _queue.Empty:
            return None
        finally:
            self._read_lock.release()
        if line is self._EOF:
            raise EOFError
        return line.rstrip("\r\n")

    def _read_inline(self) -> str:
        """One line, on this thread, leaving no reader behind.

        A stdin that cannot be READ is a stdin that has ENDED, which is
        _pump's own wording for the same case and the same reason: under
        pytest's capture the read raises, and the callers of this have
        one handler for "nobody answered" rather than two.
        """
        try:
            line = sys.stdin.readline()
        except Exception as e:
            logger.debug("stdin could not be read: %s", e)
            self._eof.set()
            raise EOFError
        if not line:
            self._eof.set()
            raise EOFError
        return line.rstrip("\r\n")

    def readline_masked(self, prompt: str):
        """`readline`, with the terminal not echoing (ROADMAP_v3 §49,
        slice 5a, SS59).

        Returns the typed line, or None when there is no terminal to
        type it on, the terminal cannot hide it, or stdin ended.

        WHY NOT `getpass.getpass`: it reads stdin ITSELF -- character
        by character through `msvcrt` on Windows -- which would be a
        SECOND reader of the one stdin this class exists to be the only
        reader of. Audit #100 is what that costs, and a password prompt
        is the worst place to reintroduce it: the pump would take the
        passphrase and `getpass` would wait for a line nobody is going
        to type.

        So the READ is the ordinary one and only the ECHO changes,
        which is a property of the terminal rather than of whoever is
        reading. The console simply does not draw the line on the way
        past.

        AND THE ORDINARY READ IS readline()'s, pump or none (batch 316).
        This method has no deadline, so with no pump it reads on the
        calling thread and leaves nothing behind; a pump that exists is
        the one reader, and the line comes through its queue. Starting a
        pump here, as it did, left one parked on the terminal after the
        provider store's launch prompt (ROADMAP_v3 §124), and the TUI
        that took the terminal next lost most of its keystrokes to it.

        NOT A TTY MEANS NO ANSWER, deliberately. A redirected stdin has
        no echo to turn off, so a passphrase typed into one would land
        in the pipe, the scrollback and any log capturing the run.
        None routes that to `interaction.decode`'s declining default,
        which is a refusal the user can see rather than a secret they
        cannot take back.

        NUL IS NOT A TTY EITHER, and is refused here before the prompt
        (ROADMAP_v3 §150, IC1). Windows' isatty() calls it one; only
        `_echo_off` refused it, after the prompt was printed, saying the
        terminal could not hide input when there was no terminal at all.
        """
        if not _stdin_is_terminal():
            return None
        if self._released:
            # Batch 121's handover, which this method did not honour: the
            # terminal is the TUI's now, and nobody can answer here.
            return None
        # §100: a secret is a question like any other, and the line typed
        # into it must not be a chat message -- `_read_lock` in __init__.
        with self._read_lock:
            # NO _start() HERE (batch 316): see readline().
            print(prompt, end="", flush=True)
            if self._ended():
                print()
                return None
            restore = _echo_off()
            if restore is None:
                print()
                print("  [this terminal cannot hide what you type; "
                      "nothing was read]")
                return None
            try:
                if self._thread is None:
                    try:
                        line = self._read_inline()
                    except EOFError:
                        line = self._EOF
                else:
                    line = self._lines.get()
            finally:
                restore()
                # The newline the terminal did not echo on Enter.
                print()
        if line is self._EOF:
            return None
        return line.rstrip("\r\n")


def _echo_off():
    """Turn the terminal's echo off; return a callable restoring it, or
    None when this terminal cannot do it.

    Two implementations because there is no portable one, and each is
    the platform's own mechanism rather than a library that would read
    stdin on our behalf -- which is the whole point of doing it here.
    """
    if os.name == "nt":
        try:
            import ctypes
            import ctypes.wintypes as wintypes
        except ImportError:                          # pragma: no cover
            return None
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.GetStdHandle(-10)      # STD_INPUT_HANDLE
            mode = wintypes.DWORD()
            if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                return None
            enable_echo_input = 0x0004
            if not kernel32.SetConsoleMode(
                    handle, mode.value & ~enable_echo_input):
                return None
        except (AttributeError, OSError):             # pragma: no cover
            return None

        def restore():
            kernel32.SetConsoleMode(handle, mode.value)

        return restore
    try:
        import termios
    except ImportError:                              # pragma: no cover
        return None
    try:
        fd = sys.stdin.fileno()
        before = termios.tcgetattr(fd)
    except (ValueError, OSError, termios.error):
        return None
    after = list(before)
    after[3] = after[3] & ~termios.ECHO              # lflags
    try:
        termios.tcsetattr(fd, termios.TCSADRAIN, after)
    except (OSError, termios.error):
        return None

    def restore():
        try:
            termios.tcsetattr(fd, termios.TCSADRAIN, before)
        except (OSError, termios.error):
            pass  # the terminal is gone or no longer a tty; nothing to restore

    return restore


_STDIN_READER: "_StdinReader | None" = None


def _store_passphrase_ask():
    """The masked prompt the provider store asks its passphrase on, or None
    where nobody can type one (ROADMAP_v3 §124, KS5).

    `readline_masked` already answers None for a stdin that is not a
    terminal; None HERE instead says so before anything is asked, so the
    store's refusal names the missing terminal rather than a missing answer.
    `_stdin_is_terminal`, not isatty(), so `< NUL` on Windows is that
    missing terminal too (ROADMAP_v3 §150, IC1).
    """
    if not _stdin_is_terminal():
        return None
    return lambda prompt: _stdin_reader().readline_masked(prompt)


def _stdin_reader() -> _StdinReader:
    """ONE reader per process (review §19-20 f3). Two _StdinReader pumps
    racing for one stdin is exactly the shape the class docstring
    forbids: with --attended --review the attended pump swallows the
    review walk's answers and every consent question times out to a
    reject. Both builders share this instance."""
    global _STDIN_READER
    if _STDIN_READER is None:
        _STDIN_READER = _StdinReader()
    return _STDIN_READER


def _release_terminal() -> bool:
    """Hand stdin over, for a reader that may never have been built.

    Batch 121. Reads the global rather than going through _stdin_reader(),
    because that function CREATES one -- and a launch with no startup
    prompt has nothing to release. Returns whether the terminal is
    genuinely free; see _StdinReader.release_terminal.
    """
    if _STDIN_READER is None:
        return True
    return _STDIN_READER.release_terminal()


def build_attended_provider(honour_run_scope: bool = False,
                            timeout=_DEFAULT_TIMEOUT):
    """A ResponseChannel that asks at the terminal (§25 R9, §23 AC1).

    ONE channel for every kind of question the CLI can be asked, replacing
    §25's ApprovalProvider. `ask` dispatches on request.kind; adding a kind
    means adding a branch here, not a second builder and a second parameter
    threaded through four layers.

    honour_run_scope=False for ATTENDED RESEARCH: that mode exists for
    per-call supervision, so one yes must not silently cover later calls of
    the same tool -- the shortcut §18 added for chat turns is exactly wrong
    there.

    True for CHAT (§21b M16), where the shortcut is exactly right: being
    asked about the same tool three times in one turn is the noise §18
    added grant_scope to remove.

    `timeout` is §29's N2: the deadline belongs to the CHANNEL, not to
    the kind of question. What decides whether a prompt may expire is
    whether there is a RUN waiting on the answer -- so the two run-backed
    builders pass ATTENDED_APPROVAL_TIMEOUT_S and are unchanged, while
    --init builds one with timeout=None and its prompts wait as long as
    the user needs. Reading the constant inside each handler instead
    would let the KIND decide, which gets it wrong in both directions: a
    startup prompt would expire on someone who stepped away, and a
    mid-run CONFIRM would block the run forever -- #100's own defect,
    in the batch that fixes #100.
    """
    from core import interaction

    if timeout is _DEFAULT_TIMEOUT:
        timeout = config.ATTENDED_APPROVAL_TIMEOUT_S
    reader = _stdin_reader()
    # Rendered into the prompts, so one cannot promise a deadline it does
    # not have. QUESTION never showed one and still does not.
    clock = f" ({timeout}s)" if timeout else ""

    def _render_params(params: dict) -> None:
        import json as _json
        try:
            rendered = _json.dumps(params, indent=2, default=str)
        except (TypeError, ValueError):
            rendered = repr(params)
        for line in rendered.splitlines():
            print(f"  {line}")

    def _asker(payload: dict, visible) -> None:
        """Name the run that raised this, when it is not the conversation.

        §47 put `asking_agent` / `asking_depth` on every payload that can
        be raised from inside a run -- core/loop.py writes them onto an
        approval, and the `ask_user` tool onto a question -- and rendered
        them in the TUI only. This shell dropped all three, which is the
        gap `_approval` below names in its own comment: a kind one shell
        renders and the other drops looks perfectly wired up (D12). Found
        by the second round of reviewing §47, batch 76.

        It matters most where the subject of the question is a NAME. NA9
        means three children of one response can each be spawning a
        grandchild, and their three sign-offs name the grandchild and
        nothing else -- three identical prompts on the one stdin reader.

        DIRECTLY UNDER THE BRACKETED HEADER, above the candidates or the
        payload, at every site: one placement rule rather than three, and
        the same position relative to the header that the modal gives it.

        Silent at depth 0, which is SCOPE rather than a gap -- the asking
        run is then the conversation being watched.
        """
        asked_by = payload.get("asking_agent")
        if asked_by:
            print(f"  asked by {visible(asked_by)} "
                  f"(depth {payload.get('asking_depth') or 0})")

    def _approval(request) -> bool:
        # Every untrusted field below goes through one `visible`
        # (batch 152), and `visible.warn()` is what tells the user that
        # something did. `reveal=True` since batch 160: this is the one
        # prompt where a person authorises what the text says.
        visible = _Visible(reveal=True)
        # ROADMAP_v3 §142 (LE3). A file tool's own request_payload marks a
        # prompt not to answer on reflex; the mark heads it, and the notice
        # that names the real file moves up to sit right under it.
        warned = bool(request.payload.get("warning"))
        mark = f"{_warning_mark()} " if warned else ""
        print(f"\n[approval] {mark}{visible(request.payload.get('tool_name'))}")
        if warned and request.notice:
            print(f"  {_warning_mark()} {visible(request.notice)}")
        # Under the header, above everything the agent wrote -- see
        # `_asker`, which is the one placement rule for the three kinds.
        _asker(request.payload, visible)
        # §46 (EP1). The subject of the question, first. The TUI pins it
        # because a modal has a bottom edge; a terminal does not, so
        # here it is placement rather than rescue -- but a kind one
        # shell renders and the other drops is D12's wired-up-but-
        # invisible gap, the same argument that put the reason below in
        # both. None for every tool that declares no headline.
        headline = request.payload.get("headline")
        if headline:
            # `splitlines()` splits on a carriage return as well as a
            # newline, so a CR in a headline became a second $-prefixed
            # line rather than an overwrite even before this batch --
            # measured, and the doubled prefix is what showed it. The
            # escape is what did the damage.
            for line in str(headline).splitlines():
                print(f"  $ {visible(line)}")
        if request.notice and not warned:
            print(f"  {visible(request.notice)}")
        # §42 (RA6). Same order as the modal -- the computed notice,
        # then the agent's own claim, then the payload. Shown here as
        # well as in the TUI because a kind one shell renders and the
        # other silently drops is D12's wired-up-but-invisible gap,
        # and the CLI is where an unattended-looking run is watched
        # from.
        reason = request.payload.get("rationale")
        print("  reason (the agent's own words, unverified): "
              f"{visible(reason) if reason else '(none given)'}")
        _render_params(request.payload.get("params") or {})
        visible.warn()
        answer = reader.ask(f"  Allow? [y/N]{clock}: ", timeout)
        if answer is None:
            print("  [no answer — denied; the run continues]")
            return False
        return answer.strip().lower() in ("y", "yes")

    def _question(request):
        """Put the model's question to a terminal (§23 slice 2).

        D12 makes this mandatory, not optional: a kind the CLI does not
        render falls through `ask` to None, which interaction.decode turns
        into the declining default -- so the tool would report "the user did
        not answer" on every CLI run while looking wired up. CONFIRM and
        CHOICE are in exactly that state today, reachable only because
        /init supplies its own callbacks instead of using the channel.

        All four affordances, and the same three-way answer the modal gives:
        numbers choose, free text answers in the user's own words, `d`
        defers, and an empty line is no answer at all.
        """
        payload = request.payload
        options = [str(o) for o in (payload.get("options") or ())]
        multi = bool(payload.get("multi_select"))
        allow_text = payload.get("allow_text", True) is not False

        visible = _Visible()
        print(f"\n[question] {visible(payload.get('question', ''))}")
        # The one site where the header already carries the model's own
        # words, so the label follows them rather than preceding them --
        # the same order `_approval` keeps for its headline, and for the
        # reason its comment gives: a terminal has no bottom edge, so
        # this is placement rather than rescue.
        _asker(payload, visible)
        for index, option in enumerate(options, start=1):
            print(f"  {index}. {visible(option)}")
        how = []
        if options:
            how.append("numbers separated by spaces" if multi else "a number")
        if allow_text:
            how.append("your own answer")
        how.append("'d' to discuss it instead")
        prompt = f"  {', or '.join(how)} (blank to skip): "

        visible.warn()
        answer = reader.ask(prompt, timeout)
        if answer is None:
            print("  [no answer — the model will be told nobody replied]")
            return None
        cleaned = answer.strip()
        if not cleaned:
            return None
        if cleaned.lower() in ("d", "discuss"):
            return {"defer": True}

        # Numbers pick options; anything else is the user's own words. A
        # mixed line is read as text rather than half-parsed -- "2 but only
        # if X" is a sentence, not a selection, and treating it as option 2
        # would drop the condition the user attached to it.
        pieces = cleaned.replace(",", " ").split()
        if pieces and all(p.isdigit() for p in pieces):
            chosen = [options[int(p) - 1] for p in pieces
                      if 1 <= int(p) <= len(options)]
            if chosen:
                return {"options": chosen[:1] if not multi else chosen,
                        "text": ""}
            print("  [none of those were option numbers — treating it as text]")
        if not allow_text:
            return None
        return {"options": [], "text": cleaned}

    def _sources(request):
        """A research run's question about the sources it could not read
        (ROADMAP_v3 §113, WT5). Waits `wait_s` from the payload -- 0 is
        until answered -- not this provider's approval timeout.

        A number chooses one of the three answers; anything else is a note
        the next attempt is given; a blank line is no answer, which the run
        reads as "proceed without them"."""
        payload = request.payload
        choices = list(payload.get("choices") or ())
        options = [str(o) for o in (payload.get("options") or ())]
        visible = _Visible()
        print(f"\n[sources] {visible(payload.get('title', ''))}")
        body = payload.get("body", "")
        if body:
            print(visible(body))
        for index, option in enumerate(options, start=1):
            print(f"  {index}. {visible(option)}")
        visible.warn()
        wait = payload.get("wait_s") or 0
        answer = reader.ask("  a number, or your own answer (blank to "
                            "proceed without them): ", wait or None)
        if answer is None:
            print("  [no answer -- the run goes on without those sources]")
            return None
        cleaned = answer.strip()
        if not cleaned:
            return None
        if cleaned.isdigit() and 1 <= int(cleaned) <= len(choices):
            return {"choice": choices[int(cleaned) - 1], "text": ""}
        return {"choice": None, "text": cleaned}

    def _signoff(request):
        """Per-tool subagent sign-off (§23 AC1b).

        Three answers, and the terminal has to offer all three: a name
        list grants those, empty grants none but still spawns, and a
        refusal denies the spawn. None for anything unparsed is
        belt-and-braces -- interaction.decode does it too -- but saying
        so out loud beats leaving the user to infer it from a spawn that
        quietly did not happen.
        """
        visible = _Visible()
        agent = request.payload.get("agent", "the subagent")
        candidates = list(request.payload.get("candidates") or [])
        if not candidates:
            print(f"\n[subagent] {visible(agent)} needs no approval-gated "
                  "tools.")
            # BOTH branches, as the modal splices it into both of its own:
            # a nested spawn of an agent with no gated tools reaches this
            # one, and `agent` here is the run about to be SPAWNED.
            _asker(request.payload, visible)
            visible.warn()
            answer = reader.ask(f"  Run it? [y/N]{clock}: ", timeout)
            if answer and answer.strip().lower() in ("y", "yes"):
                return set()
            print("  [the spawn was refused]")
            return None
        print(f"\n[subagent] {visible(agent)} may be granted, for this "
              "turn only:")
        _asker(request.payload, visible)
        for index, name in enumerate(candidates, 1):
            print(f"  {index}. {visible(name)}")
        visible.warn()
        answer = reader.ask(
            "  Grant which? [numbers / 'all' / 'none' / blank to refuse]"
            f"{clock}: ", timeout)
        if answer is None:
            print("  [no answer — the spawn was refused]")
            return None
        cleaned = answer.strip().lower()
        if not cleaned:
            return None
        if cleaned == "all":
            return set(candidates)
        if cleaned == "none":
            return set()
        chosen = set()
        for piece in cleaned.replace(",", " ").split():
            if piece.isdigit() and 1 <= int(piece) <= len(candidates):
                chosen.add(candidates[int(piece) - 1])
            else:
                print(f"  [ignoring {piece!r} — not one of the numbers above]")
        if not chosen:
            # NOTHING IN THAT LINE NAMED A TOOL (batch 152), and the
            # empty set is already taken: it is the explicit `none`, which
            # returned
            # above, and `core/loop.py` spawns on "not None". So returning
            # `chosen` here turned a mistyped refusal into an
            # authorisation to spawn -- measured, `xyz` and `0 99` both
            # spawned. This is the docstring's own "None for anything
            # unparsed is belt-and-braces", which the code did for a blank
            # line and not for a line it could not read.
            print("  [nothing there named a tool — the spawn was refused]")
            return None
        return chosen

    def _confirm(request):
        """A titled yes/no over a block of text the caller composed.

        §29 (N4), audit #7. CONFIRM and APPROVAL both answer with a bool
        and are still separate kinds, because the KIND is what tells a
        shell how to render: an approval is a gated tool call with params,
        this is prose someone wants signed off.
        """
        visible = _Visible()
        payload = request.payload
        body = payload.get("body", "")
        if body:
            print(f"\n{visible(body)}")
        title = visible(payload.get("title", "Proceed?"))
        visible.warn()
        answer = reader.ask(f"  {title} [y/N]{clock}: ", timeout)
        if answer is None:
            print("  [no answer — nothing was done]")
            return False
        return answer.strip().lower() in ("y", "yes")

    def _choice(request):
        """Exactly one of the options offered, or nothing.

        Renders from the payload the TUI already established rather than
        from anything --init-shaped, so the two shells put the same
        question. Three ways in, because the terminal should not be worse
        at this than the modal: a number, a unique prefix (which is what
        makes `s` mean software without anything hard-coding it), or a
        bare Enter to take the suggestion.
        """
        visible = _Visible()
        payload = request.payload
        options = [str(o) for o in (payload.get("options") or ())]
        proposal = payload.get("proposal")
        if payload.get("blank"):
            print("\nThis folder is empty, so there is nothing to go on.")
        elif proposal:
            print(f"\nThis looks like a {visible(proposal)} project — "
                  f"{visible(payload.get('reason', 'no reason given'))}.")
        # The LABELS are scrubbed and the returned value is not: what this
        # kind answers with has to be the option as it was offered, since
        # decode validates the answer against that list (and a scrubbed
        # answer would fail that check for the one reason that is not the
        # user's fault).
        labels = " or ".join(f"[{o[:1]}]{o[1:]}" for o in
                             (visible(o) for o in options))
        accepts = " (enter accepts the suggestion)" if proposal else ""
        visible.warn()
        answer = reader.ask(f"  {labels}?{accepts}{clock}: ", timeout)
        if answer is None:
            print("  [no answer — nothing was chosen]")
            return None
        cleaned = answer.strip()
        if not cleaned:
            # None when there was no proposal, which decode reads as the
            # declining default -- not as a pick made on the user's behalf.
            return proposal
        if cleaned.isdigit() and 1 <= int(cleaned) <= len(options):
            return options[int(cleaned) - 1]
        matched = [o for o in options
                   if o.lower().startswith(cleaned.lower())]
        if len(matched) == 1:
            return matched[0]
        # The SECOND rendering of the same list, and the one a reader
        # does not think of as display -- found by the relation test
        # rather than by reading this function (batch 152).
        print(f"  [{cleaned!r} is not one of: "
              f"{', '.join(visible(o) for o in options)}]")
        return None

    def _review(request):
        return _prompt_review_decision(
            reader, request.payload.get("finding") or {},
            request.payload.get("round", 0), timeout)

    # §29 (N4). A TABLE, not an if-chain, so the set of kinds this shell
    # can render is a value a test can compare against
    # interaction.SAFE_DEFAULTS -- which is already the canonical registry,
    # since decode() raises on anything not in it.
    #
    # Audit #7 is what a missing branch costs: the kind falls through to
    # None, decode turns that into the declining default, and the feature
    # reports "the user did not answer" on every CLI run while looking
    # perfectly wired up. CONFIRM and CHOICE sat in that state through two
    # sections. A runtime warning would only fire once someone reached the
    # branch, which is exactly the condition nobody noticed.
    def _secret(request):
        """SS59 on the CLI. Masked, and it names nothing it reads.

        A missing branch here is audit #7's shape -- the kind falls
        through to None, decode turns that into the declining default,
        and the feature reports "nobody answered" on every CLI run
        while looking perfectly wired up. The parity test against
        `interaction.SAFE_DEFAULTS` is what makes adding a kind
        without this a FAILURE rather than a later discovery.
        """
        visible = _Visible()
        payload = request.payload
        print()
        print(visible(payload.get("title", "Enter a secret")))
        body = payload.get("body", "")
        if body:
            print(visible(body))
        visible.warn()
        answer = reader.readline_masked("  (not shown as you type): ")
        if answer is None:
            print("  [nothing was entered]")
            return None
        return answer

    handlers = {
        interaction.APPROVAL: _approval,
        interaction.SECRET: _secret,
        interaction.SUBAGENT_SIGNOFF: _signoff,
        interaction.QUESTION: _question,
        interaction.SOURCES: _sources,
        interaction.REVIEW: _review,
        interaction.CONFIRM: _confirm,
        interaction.CHOICE: _choice,
    }

    def ask(request):
        handler = handlers.get(request.kind)
        if handler is None:
            # An unrecognised kind is a bug in whoever built the Request,
            # and interaction.decode raises on one. Returning None here
            # lets that happen rather than inventing an answer for a
            # question this shell does not know how to put.
            return None
        return handler(request)

    channel = interaction.ResponseChannel(
        ask=ask, honour_run_scope=honour_run_scope)
    # Read by the parity test; nothing in production branches on it.
    channel.rendered_kinds = frozenset(handlers)
    return channel


def run_secrets_command(args) -> int:
    """`--secrets ...`, ROADMAP_v3 §49 slice 5a (SS56-SS62).

    Runs no model, touches no thread, and exits -- beside --memories for
    that reason.

    EVERY VALUE IS READ AT A MASKED PROMPT AND NONE IS TAKEN FROM ARGV.
    That is not a convenience: on every platform this runs on, another
    process can read this one's command line, and on a shell it also lands
    in the history file. A `--secrets set name VALUE` spelling would have
    been shorter and would have leaked the secret to disk before the store
    ever encrypted it.

    Prints names, counts and outcomes. Never a value (SS62).
    """
    from security import secrets

    parts = list(args.secrets)
    verb = parts[0].lower()
    rest = parts[1:]
    reader = _stdin_reader()

    def ask(prompt: str):
        value = reader.readline_masked(prompt)
        if value is None:
            print("  [nothing was entered]")
        return value

    def unlocked() -> bool:
        if secrets.is_unlocked():
            return True
        if not secrets.exists():
            print(f"No secrets store. --secrets set <name> creates one at "
                  f"{secrets.store_path()}.")
            return False
        answer = ask("Master passphrase (not shown as you type): ")
        if not answer:
            return False
        try:
            secrets.unlock(answer)
        except secrets.StoreUnreadable as exc:
            # ABOVE the SecretsError arm, and it cannot be otherwise: a
            # subclass has to be caught first or the base arm takes it.
            # That ordering is not what makes this safe, though -- the TYPE
            # is. `WrongPassphrase` is deliberately NOT a StoreUnreadable,
            # so the recovery text cannot reach someone who simply typed
            # their passphrase wrong (batch 108).
            print(f"[error] {exc}")
            print(secrets.recovery_hint())
            return False
        except secrets.SecretsError as exc:
            print(f"[error] {exc}")
            return False
        return True

    if verb == "status":
        if not secrets.exists():
            print(f"No secrets store. It would live at "
                  f"{secrets.store_path()}.")
        else:
            print(f"Secrets store present at {secrets.store_path()}.")
        return 0

    if verb == "list":
        if not unlocked():
            return 1
        entries = secrets.names()
        if not entries:
            print("No secrets stored.")
        else:
            print("Stored secrets (names only):")
            for name in entries:
                print(f"  {name}")
        return 0

    if verb == "delete":
        if not rest:
            print("Usage: --secrets delete <name>")
            return 2
        if not unlocked():
            return 1
        if secrets.delete(rest[0]):
            print(f"Deleted {rest[0]}.")
            return 0
        print(f"No secret named {rest[0]}.")
        return 1

    if verb == "set":
        if not rest:
            print("Usage: --secrets set <name>")
            return 2
        name = rest[0]
        if not secrets.exists():
            print("Creating a new secrets store. There is no recovery for "
                  "a forgotten passphrase: delete the file and start again.")
            first = ask("Choose a master passphrase: ")
            if not first:
                return 1
            try:
                secrets.create(first)
            except secrets.SecretsError as exc:
                print(f"[error] {exc}")
                return 1
        elif not unlocked():
            return 1
        value = ask(f"Value for {name}: ")
        if not value:
            return 1
        try:
            secrets.put(name, value)
        except secrets.SecretsError as exc:
            print(f"[error] {exc}")
            return 1
        print(f"Saved {name}.")
        # SS58's reuse offer, in the CLI's own idiom.
        twin = secrets.twin_name(name)
        if twin:
            answer = _ask(f"Also save the same value as {twin}? [y/N]: ")
            if answer.strip().lower().startswith("y"):
                try:
                    secrets.put(twin, value)
                except secrets.SecretsError as exc:
                    print(f"[error] {exc}")
                    return 1
                print(f"Saved {twin}.")
        return 0

    print("Usage: --secrets status | list | set <name> | delete <name>")
    return 2


_SSH_USAGE = "Usage: --ssh list | use NAME | add | edit NAME | delete NAME"

#: The fields `--ssh add` and `--ssh edit` ask for, in the TUI form's order,
#: each with its label (ST34). The host key and the secrets follow.
_SSH_FIELDS = (
    ("name", "Name"),
    ("host", "Host"),
    ("user", "User to log in as"),
    ("port", "Port"),
    ("identity_file", "Key file (empty: ssh's default keys and the agent's)"),
    ("remote_workspace",
     "Remote folder (the absolute path every command starts in)"),
)


class _SshCancelled(Exception):
    """Ctrl+C, Ctrl+D or an ended stdin while `--ssh` asks: nothing is
    saved."""


def _ssh_print(*lines) -> None:
    """Print text that holds what a file or a server said -- the targets
    file, ~/.ssh/config, known_hosts, a host key -- through `_Visible`, so
    nothing in it can redraw the terminal, and say so once if something
    tried (batch 152's rule for the CLI)."""
    visible = _Visible()
    cleaned = [visible(line) for line in lines]
    for line in cleaned:
        print(line)
    visible.warn()


def _ssh_backend_off_words() -> str:
    """The sentence for a target listed or picked while the backend is off."""
    if posture.current().allow_ssh_backend:
        return ""
    return ("The SSH backend is off: ssh_commands: ask in config.yaml or "
            "/config turns it on, from the next launch.")


def _ssh_open_store(reader, why: str, create: bool) -> bool:
    """Open the secrets store for a save or a delete that touches it, asking
    for the master passphrase at a masked prompt -- or for a new one when
    *create* and there is no store (ST19, ST20). Whether it is open, or may
    stay shut because there is nothing in it to touch."""
    from security import secrets

    if secrets.is_unlocked():
        return True
    if not secrets.exists():
        if not create:
            return True
        print(f"{why} There is no secrets store yet, so this makes one at "
              f"{secrets.store_path()}. There is no recovery for a forgotten "
              f"passphrase: delete the file and start again.")
        first = reader.readline_masked(
            "Choose a master passphrase (not shown as you type): ")
        if not first:
            print("No master passphrase was chosen, so no secrets store was "
                  "made.")
            return False
        try:
            secrets.create(first)
        except secrets.SecretsError as exc:
            print(f"[error] The secrets store could not be made: {exc}.")
            return False
        return True
    print(f"{why} It is at {secrets.store_path()}.")
    answer = reader.readline_masked(
        "Master passphrase (not shown as you type): ")
    if not answer:
        print("The secrets store stayed locked.")
        return False
    try:
        secrets.unlock(answer)
    except secrets.WrongPassphrase:
        print("That passphrase did not open the secrets store.")
        return False
    except secrets.StoreUnreadable as exc:
        # Above the SecretsError arm, for run_secrets_command's reason: the
        # recovery text is for a file that cannot be read, never for a
        # passphrase typed wrong (batch 108).
        print(f"[error] {exc}")
        print(secrets.recovery_hint())
        return False
    except secrets.SecretsError as exc:
        print(f"[error] The secrets store could not be opened: {exc}.")
        return False
    return True


def run_ssh_command(args) -> int:
    """`--ssh ...`: SSH targets from the command line (ROADMAP_v3 §149, ST10,
    ST34-ST36, ST40).

    Beside --secrets, and for its reasons: no model call, no MCP server, no
    thread; and every secret typed at a masked prompt on the ONE stdin
    reader, never on the command line, where every process on the machine
    can read it, and never through `getpass`, which would be a second
    reader (SS59).

    THE TUI'S /ssh FORM, AS PROMPTS. What a save and a delete MEAN --
    which entries a rename moves, what a removal deletes, the flags
    recorded, the words that report it -- is `ssh_targets`', the calls the
    form makes, so the two shells cannot drift. Only the asking is here.

    Prints names, addresses and outcomes; never a value.
    """
    import ssh_targets

    parts = list(args.ssh)
    verb, rest = parts[0].lower(), parts[1:]
    wanted = {"list": 0, "add": 0, "use": 1, "edit": 1, "delete": 1}
    if verb not in wanted or len(rest) != wanted[verb]:
        print(_SSH_USAGE)
        return 2
    store = ssh_targets.load()
    if store.unreadable:
        _ssh_print(f"[error] The SSH targets file {store.path} cannot be "
                   f"read: {store.unreadable}. Fix it or move it aside: "
                   f"--ssh never writes over it, because that would lose the "
                   f"targets saved in it.")
        return 1
    if verb == "list":
        return _ssh_list(store)
    if verb == "use":
        return _ssh_use_command(rest[0])
    if verb == "delete":
        return _ssh_delete_command(rest[0])
    return _ssh_form_command(rest[0] if rest else None)


def _ssh_list(store) -> int:
    """`--ssh list`: every target with what it holds, never a value. The
    rows are the TUI picker's (ST41)."""
    import ssh_targets

    if store.empty:
        print(f"No SSH targets are saved. `venastine --ssh add` adds one; "
              f"they are kept in {store.path}.")
    else:
        _ssh_print(f"SSH targets in {store.path}:",
                   *(f"  {ssh_targets.row(store, name)}"
                     for name in store.names))
        if ssh_targets.active()[0] is None:
            print("No target is active: `venastine --ssh use NAME` picks "
                  "one.")
    off = _ssh_backend_off_words()
    if off:
        print(off)
    return 0


def _ssh_use_command(name: str) -> int:
    """`--ssh use NAME` (ST8): the target SSH commands go to from the next
    launch."""
    import ssh_targets

    store = ssh_targets.load()
    if store.active == name and store.get(name) is not None:
        _ssh_print(f"`{name}` is already the active SSH target.")
        return 0
    try:
        ssh_targets.use(name)
    except ssh_targets.TargetsError as exc:
        _ssh_print(f"[error] {exc}")
        return 1
    target = ssh_targets.load().get(name)
    _ssh_print(f"SSH commands now go to `{name}` ({target.address}), from "
               f"the next launch.")
    off = _ssh_backend_off_words()
    if off:
        print(off)
    return 0


def _ssh_delete_command(name: str) -> int:
    """`--ssh delete NAME`: asked first, with what it removes (ST20, ST21);
    the master passphrase when the store may hold the target's secrets and
    is locked, and a refusal deletes nothing."""
    import ssh_targets
    from security import secrets

    store = ssh_targets.load()
    if store.get(name) is None and name not in store.problems:
        _ssh_print(f"There is no SSH target called `{name}`.")
        return 1
    body, may_hold = ssh_targets.delete_question(name)
    was_active = ssh_targets.active_name() == name
    _ssh_print(body)
    if _ask("Delete it? [y/N]: ").strip().lower() not in ("y", "yes"):
        _ssh_print(f"`{name}` is kept.")
        return 1
    if may_hold and secrets.exists() and not secrets.is_unlocked():
        if not _ssh_open_store(_stdin_reader(),
                               f"Deleting `{name}` deletes its secrets too, "
                               f"so the secrets store must be open.",
                               create=False):
            _ssh_print(f"`{name}` was not deleted.")
            return 1
    try:
        removed = ssh_targets.delete_with_secrets(name)
    except ssh_targets.TargetsError as exc:
        _ssh_print(f"[error] {exc}")
        return 1
    _ssh_print(ssh_targets.deleted_words(name, removed, was_active))
    return 0


def _ssh_form_command(old) -> int:
    """`--ssh add` (old None) and `--ssh edit NAME`: the form's fields
    asked one at a time (ST34), the alias import and the host key's fetch,
    copy and paste offered (ST35), each secret asked about in turn (ST36),
    whether to make it the active target (ST40), then one save -- the
    form's. A terminal is required: a password typed into a pipe would land
    in it unmasked, and Windows' NUL is no terminal either, though its
    isatty() says it is (`_stdin_is_terminal`, ROADMAP_v3 §150, IC1)."""
    import ssh_targets

    attended = _stdin_is_terminal()
    spelled = "--ssh add" if old is None else f"--ssh edit {old}"
    if not attended:
        _ssh_print(f"[error] {spelled} asks its questions at a terminal, and "
                   f"stdin is not one: a password typed into a pipe would "
                   f"land there unmasked. Nothing was changed.")
        return 1
    store = ssh_targets.load()
    if old is None:
        fields = {"name": "", "host": "", "user": "",
                  "port": str(ssh_targets.DEFAULT_PORT), "identity_file": "",
                  "remote_workspace": "", "host_key": ""}
        stored = (False, False, False)
    else:
        if old in store.problems:
            _ssh_print(f"[error] The SSH target `{old}` in {store.path} "
                       f"cannot be read: {store.problems[old]}. Fix it in the "
                       f"file, or delete it with `--ssh delete {old}`.")
            return 1
        target = store.get(old)
        if target is None:
            _ssh_print(f"There is no SSH target called `{old}`. `--ssh add` "
                       f"adds one.")
            return 1
        fields = {"name": target.name, "host": target.host,
                  "user": target.user, "port": str(target.port),
                  "identity_file": target.identity_file,
                  "remote_workspace": target.remote_workspace,
                  "host_key": target.host_key}
        stored = target.stored
    reader = _stdin_reader()
    form = _SshPrompts(reader, old, fields, stored)
    try:
        answer = form.ask()
    except (_SshCancelled, EOFError, KeyboardInterrupt):
        print()
        print("Nothing was saved.")
        return 1
    return _ssh_save(reader, old, answer, stored)


def _ssh_save(reader, old, answer: dict, stored) -> int:
    """Save a filled form the way the TUI's form is saved (ST19): the
    passphrase first when the save touches the secrets store, and a
    dismissal or a wrong one saves nothing."""
    import ssh_targets

    problem = ssh_targets.form_refusal(answer, old, stored)
    if problem:
        _ssh_print(f"[error] {problem} Nothing was saved.")
        return 1
    new = answer["name"]
    values, copies, remove = ssh_targets.secret_plan(answer, old, new, stored)
    if values or copies or remove:
        if not _ssh_open_store(reader, f"Saving the SSH target `{new}` writes "
                                       f"its secrets to the secrets store.",
                               create=bool(values)):
            print("Nothing was saved.")
            return 1
    try:
        saved = ssh_targets.save_form(answer, old, stored)
    except ssh_targets.FormRefused as exc:
        _ssh_print(f"[error] {exc} Nothing was saved.")
        return 1
    except ssh_targets.TargetsError as exc:
        _ssh_print(f"[error] {exc}")
        return 1
    _ssh_print(ssh_targets.saved_words(old, saved, answer,
                                       when="the next launch"))
    off = _ssh_backend_off_words() if answer.get("use") else ""
    if off:
        print(off)
    return 0


class _SshPrompts:
    """The questions of `--ssh add` and `--ssh edit`, on the one stdin
    reader (ST34-ST36, ST40). Answers are checked as they are given and a
    bad one is explained and asked again; Enter keeps the value in
    brackets, and `-` clears an optional one."""

    def __init__(self, reader, old, fields: dict, stored) -> None:
        self._reader = reader
        self._old = old
        self._fields = dict(fields)
        self._stored = stored

    def _line(self, prompt: str) -> str:
        visible = _Visible()
        prompt = visible(prompt)
        visible.warn()
        return self._reader.readline(prompt).strip()

    def _masked(self, prompt: str) -> str:
        value = self._reader.readline_masked(prompt)
        if value is None:
            raise _SshCancelled
        return value

    def _choose(self, prompt: str, choices: dict) -> str:
        """One of *choices*' values, by the letter or the word typed."""
        while True:
            typed = self._line(prompt).lower()
            if typed in choices:
                return choices[typed]
            letters = sorted({key for key in choices if len(key) == 1})
            print(f"  Type one of {', '.join(letters)}, or press Enter.")

    def ask(self) -> dict:
        import ssh_targets

        if self._old is None:
            print("A new SSH target. Each answer is checked as you give it; "
                  "Ctrl+C or Ctrl+D leaves without saving anything.")
        else:
            _ssh_print(f"Editing the SSH target `{self._old}`. Enter keeps "
                       f"the value in brackets; Ctrl+C or Ctrl+D leaves "
                       f"without saving anything.")
        self._offer_import()
        for field, label in _SSH_FIELDS:
            self._ask_field(field, label)
        self._ask_host_key()
        typed, sudo_from_login = self._ask_secrets()
        use = self._ask_use()
        return {**self._fields, "port": self._fields["port"]
                or str(ssh_targets.DEFAULT_PORT), "secrets": typed,
                "sudo_from_login": sudo_from_login, "use": use,
                "action": "save"}

    def _offer_import(self) -> None:
        """ST35: the aliases of ~/.ssh/config, numbered, when it has any.
        Picking one fills the host, user, port and key file, and the name
        only when it is empty; one that needs a jump host fills nothing
        (ST6, ST29)."""
        import ssh_targets

        path = ssh_targets.ssh_config_path()
        try:
            aliases = ssh_targets.config_aliases()
        except FileNotFoundError:
            return
        except OSError as exc:
            _ssh_print(f"{path} could not be read ({exc.strerror or exc}), so "
                       f"nothing is offered from it.")
            return
        if not aliases:
            return
        _ssh_print(f"Import from {path}? Its hosts:",
                   *(f"  {number}  {alias.name} -- {alias.summary}"
                     for number, alias in enumerate(aliases, 1)))
        while True:
            typed = self._line("Number to import, or Enter to type the "
                               "fields: ")
            if not typed:
                return
            if not typed.isdigit() or not 1 <= int(typed) <= len(aliases):
                print(f"  Type a number from 1 to {len(aliases)}, or press "
                      f"Enter.")
                continue
            alias = aliases[int(typed) - 1]
            if alias.refusal:
                _ssh_print(f"  {alias.name} was not imported: it "
                           f"{alias.refusal}. Nothing was filled in.")
                continue
            if not self._fields["name"]:
                self._fields["name"] = alias.name
            self._fields.update(host=alias.host, user=alias.user,
                                port=str(alias.port),
                                identity_file=alias.identity_file)
            _ssh_print(f"Filled in from {alias.name} in ~/.ssh/config; check "
                       f"each field below.",
                       *(f"  {note}" for note in alias.notes))
            return

    def _ask_field(self, field: str, label: str) -> None:
        import ssh_targets

        while True:
            current = self._fields[field]
            clears = " (- clears it)" if field == "identity_file" and current \
                else ""
            prompt = (f"{label} [{current}]{clears}: " if current
                      else f"{label}: ")
            typed = self._line(prompt)
            value = "" if typed == "-" else (typed or current)
            problem = ssh_targets.field_problem(field, value)
            if not problem and field == "name" and value != self._old \
                    and value in ssh_targets.load().names:
                problem = (f"There is already an SSH target called `{value}`; "
                           f"`--ssh edit {value}` edits it.")
            if problem:
                _ssh_print(f"  {problem}")
                continue
            self._fields[field] = value
            return

    def _ask_host_key(self) -> None:
        """ST35: fetch, copy from known_hosts, paste, or leave it for
        later. Nothing is pinned until the save."""
        import ssh_targets

        host, user = self._fields["host"], self._fields["user"]
        port = int(self._fields["port"])
        where = ssh_targets.lookup_name(host, port)
        while True:
            current = self._fields["host_key"]
            _ssh_print(ssh_targets.host_key_words(current) + ":")
            print(f"  f  fetch it from {host} port {port} (one connection per "
                  f"key type, stopped before login)")
            print("  k  copy it from ~/.ssh/known_hosts")
            print("  p  paste a known_hosts line")
            choices = {"f": "fetch", "fetch": "fetch", "k": "copy",
                       "copy": "copy", "p": "paste", "paste": "paste",
                       "": "done"}
            if current:
                print("  -  remove it")
                choices["-"] = "remove"
            how = self._choose("Choice, or Enter to keep it: " if current
                               else "Choice, or Enter to leave it for later: ",
                               choices)
            if how == "done":
                return
            if how == "remove":
                self._fields["host_key"] = ""
                print("  The pin is removed when you save.")
                return
            if how == "fetch":
                line = self._fetch(host, port, user, where)
            elif how == "copy":
                line = self._copy(host, port, where)
            else:
                line = self._paste(host, port)
            if line:
                self._fields["host_key"] = line
                _ssh_print(ssh_targets.host_key_words(line, picked=True)
                           + ".")
                return

    def _fetch(self, host: str, port: int, user: str, where: str):
        import ssh_targets
        from security import sandbox

        print(f"Fetching the host keys of {where}...")
        try:
            text, problem = sandbox.fetch_host_keys(host, port, user)
        except Exception as exc:  # noqa: BLE001 - said, and the question is asked again
            text, problem = "", f"No host key was fetched: {exc}"
        keys = ssh_targets.host_keys(text)
        if problem or not keys:
            _ssh_print("  " + (problem or f"No host key was fetched from "
                                          f"{where}."))
            return None
        return self._pick(keys, where)

    def _copy(self, host: str, port: int, where: str):
        import ssh_targets

        path = ssh_targets.known_hosts_path()
        try:
            keys = ssh_targets.known_host_keys(host, port)
        except FileNotFoundError:
            print(f"  There is no {path}.")
            return None
        except OSError as exc:
            print(f"  {path} could not be read ({exc.strerror or exc}).")
            return None
        if not keys:
            _ssh_print(f"  {path} holds no key for {where}.")
            return None
        return self._pick(keys, where)

    def _paste(self, host: str, port: int):
        import ssh_targets

        line = self._line("Paste one known_hosts line: ")
        if not line:
            return None
        problem = ssh_targets.host_key_problem(line, host, port)
        if problem:
            _ssh_print(f"  That line cannot be pinned: {problem}.")
            return None
        return line

    def _pick(self, keys: list, where: str):
        """The offered keys by number, with their fingerprints and the
        server's check, and the changed-key warning (ST28, ST33)."""
        import ssh_targets

        pinned = self._fields["host_key"]
        lines = [f"Pin which host key of {where}?"]
        changed = ssh_targets.changed_key_warning(pinned, keys)
        if changed:
            lines.append(f"  [!] {changed}")
        for number, key in enumerate(keys, 1):
            row = ssh_targets.key_row(key, pinned).replace("\n", "\n     ")
            lines.append(f"  {number}  {row}")
        lines.append("Pick the one whose fingerprint the server prints. "
                     "Saving pins it.")
        _ssh_print(*lines)
        while True:
            typed = self._line("Number, or Enter for none: ")
            if not typed:
                return None
            if typed.isdigit() and 1 <= int(typed) <= len(keys):
                return keys[int(typed) - 1].line
            print(f"  Type a number from 1 to {len(keys)}, or press Enter.")

    def _ask_secrets(self) -> tuple:
        """ST36: a question about each secret in turn -- store one when
        none is, keep, replace or remove one that is -- and for sudo, the
        login password's value. `(typed, sudo_from_login)` in the form's
        shape: a value to store, "" to remove, None to keep."""
        import ssh_targets

        typed = dict.fromkeys(ssh_targets.SECRET_SUFFIXES)
        sudo_from_login = False
        login_held = self._stored[ssh_targets.SECRET_SUFFIXES.index("login")]
        for (suffix, words), held in zip(ssh_targets.SECRET_WORDS,
                                         self._stored):
            login_there = bool(typed["login"]) or (
                typed["login"] is None and login_held is not False)
            offer_login = suffix == "sudo" and login_there
            choices = {"": "keep"}
            if held is False:
                choices.update({"y": "store", "yes": "store", "n": "keep",
                                "no": "keep"})
                if offer_login:
                    choices.update({"l": "login", "login": "login"})
                    prompt = (f"{words}: none stored. Store one, use the "
                              f"login password, or neither? [y/l/N]: ")
                else:
                    prompt = f"{words}: none stored. Store one? [y/N]: "
            else:
                state = ("stored" if held else
                         "not yet checked (the secrets store is locked)")
                choices.update({"k": "keep", "keep": "keep", "r": "store",
                                "replace": "store", "d": "remove",
                                "remove": "remove", "delete": "remove"})
                if offer_login:
                    choices.update({"l": "login", "login": "login"})
                    prompt = (f"{words}: {state}. Keep, replace, use the "
                              f"login password, or remove it? [K/r/l/d]: ")
                else:
                    prompt = (f"{words}: {state}. Keep, replace or remove "
                              f"it? [K/r/d]: ")
            how = self._choose(prompt, choices)
            if how == "store":
                typed[suffix] = self._secret_value(words)
            elif how == "remove":
                typed[suffix] = ""
            elif how == "login":
                sudo_from_login = True
        return typed, sudo_from_login

    def _secret_value(self, words: str):
        """A value, masked and checked by the secrets store's own rules;
        None when nothing was typed, which keeps what is there."""
        from security import secrets

        lower = words[0].lower() + words[1:]
        while True:
            value = self._masked(f"{words} (not shown as you type): ")
            if not value:
                print(f"  Nothing was typed, so the {lower} is unchanged.")
                return None
            problem = secrets.value_problem(value)
            if problem:
                print(f"  The {lower} cannot be stored: {problem}.")
                continue
            return value

    def _ask_use(self) -> bool:
        """ST40: asked unless it is already the active target. Yes by
        default only when none is active, so an Enter never moves commands
        to another machine."""
        import ssh_targets

        store = ssh_targets.load()
        if self._old is not None and store.active == self._old:
            return False
        current, _reason = ssh_targets.active()
        if current is None:
            answer = self._line("Make it the active target, where SSH "
                                "commands go? [Y/n]: ").lower()
            return answer not in ("n", "no")
        answer = self._line(f"Make it the active target in place of "
                            f"`{current.name}`? [y/N]: ").lower()
        return answer in ("y", "yes")


def run_memory_command(args) -> int:
    """`--memories` / `--forget`, ROADMAP_v2 §21b (M15).

    Listing exists to make removal usable: the model never shows ids, so
    without it `--forget` has nothing to be given. Both print the SCOPE of
    each row, because "which of these follows me to another project" is the
    question a user pruning memories is actually asking.
    """
    # cli_commands prints both, so the flags and /memories and /forget
    # cannot come to list or refuse two ways (§89).
    if args.forget:
        return 0 if forget_memory(args.forget, "--memories") else 1
    print_memories()
    return 0


def run_resume_list() -> int:
    """A bare `--resume` (ROADMAP_v3 §98): the runs that can be resumed,
    newest first, and how to resume one. The CLI's picker, since a line
    shell has nothing to pick with. The first eight characters of an id
    are shown because they are what `--resume` needs."""
    from core.reasoning.resume import resumable_runs
    for line in resume_list_lines(resumable_runs()):
        print(line)
    return 0


def resume_list_lines(runs) -> list:
    """The listing `run_resume_list` prints, as lines a test can read."""
    if not runs:
        return ["No failed, abandoned or scouted research run to resume."]
    lines = ["Research runs that can be resumed, newest first:"]
    for row in runs:
        status = ("stopped, or still running elsewhere"
                  if row["status"] == "running" else row["status"])
        started = row["started_at"]
        when = (started.strftime("%Y-%m-%d %H:%M")
                if hasattr(started, "strftime") else str(started or ""))
        where = (f"cannot resume: {row['note']}" if row.get("note")
                 else f"resumes {row['stage']}")
        query = ansi.for_display(str(row["user_query"]))
        if len(query) > 60:
            query = query[:59] + "…"
        lines.append(f"  {str(row['id'])[:8]}  {when}  {status}  {where}")
        lines.append(f"            {query}")
    lines.append("Resume one with: venastine --resume <id>")
    return lines


def run_summary_command(args, provider_name: str, model: str) -> int:
    """`--summary [thread]`, ROADMAP_v2 §21c (M21).

    Prints one thread's distilled summary and exits. DESCRIBES, DOES NOT FOLD
    (M20): the thread is left exactly as it is, unlike the automatic
    compaction a chat session performs on itself.

    Falls back to `--thread` when no id is given, so `--thread <id> --summary`
    reads the way it sounds.
    """
    from core import compaction

    raw = (args.summary or "").strip() or (str(args.thread) if args.thread else "")
    if not raw:
        print("--summary needs a thread id, or a --thread to take one from.")
        return 1
    try:
        thread_id = UUID(raw)
    except ValueError:
        print(f"Not a thread id: {raw!r}.")
        return 1

    notice = compaction.summarize_thread(thread_id, model, provider_name)
    if notice is None:
        print(f"Nothing to summarise in thread {thread_id}.")
        return 1
    if not notice.get("fresh"):
        print(f"[stored summary of {thread_id}; the thread has not changed "
              f"since]")
    print(notice["text"])
    return 0


def run_init_command(args, provider_name: str, model: str) -> int:
    """`--init`, ROADMAP_v2 §24 (M21's precedent again).

    A flag because the CLI had no command layer when it was written, and
    `/init` is still not one of its commands (core/commands.py says why);
    everything else -- which document set, whether an existing file is
    overwritten, whether workspace trust is re-granted -- is decided in
    project_init.generator, exactly as it is for the TUI's /init.

    The two shell-supplied capabilities are consent and rendering. On a pipe
    there is no consent route, so `confirm` stays None and the generator
    reports what it WOULD write without writing it (I5/V6).
    """
    from project_init import doc_sets
    from project_init.generator import InitError, channel_callbacks, generate

    kind = None
    if args.research_project and args.software_project:
        print("Pass at most one of --research-project / --software-project.")
        return 1
    if args.research_project:
        kind = doc_sets.RESEARCH
    elif args.software_project:
        kind = doc_sets.SOFTWARE

    # `--project-config` alone is the configuration and nothing else: no
    # kind question, no initializer, no spend. Named with a kind, it is
    # both under one consent. Same rule as the TUI's `/init --config`,
    # because it is the same command.
    scaffold_docs = not args.project_config or kind is not None

    interactive = _stdin_is_terminal()

    # §29 (N5). Down the same channel as every other CLI question, with
    # the shared decoder instead of two guards written by hand here.
    # §23 slice 1 said this was the design -- "generate()'s
    # confirm/choose_kind parameters are unchanged, they are a
    # shell-agnostic API the CLI implements too" -- and moved the TUI. The
    # CLI is the half that was never moved, which is audit #7.
    #
    # timeout=None (N2) because there is no run waiting on the answer. A
    # 600s deadline here would discard the answer of someone who stepped
    # away mid-decision and came back, and there is nothing it would keep
    # moving in the meantime.
    channel = build_attended_provider(timeout=None) if interactive else None
    confirm_cb, choose_cb = (channel_callbacks(channel) if interactive
                             else (None, None))

    try:
        notice = generate(
            model=model,
            provider_name=provider_name,
            kind=kind,
            confirm=confirm_cb,
            notify=print,
            choose_kind=choose_cb,
            scaffold_docs=scaffold_docs,
            scaffold_config=args.project_config,
        )
    except InitError as e:
        print(f"\n{ansi.for_display(e)}")
        return 1
    except OSError as e:
        # #255, batch 213, the owner's choice of both halves: generate()
        # turns the walks it knows about into InitError, and this catches
        # the filesystem error nobody has met yet, so the CLI ends with a
        # line, as the TUI's worker does, instead of a traceback. Not a
        # blanket Exception: a bug should still show its stack.
        print(f"\n[--init stopped: {ansi.for_display(e)}]")
        return 1
    print(f"\n{ansi.for_display(notice['text'])}")
    return 0


def attach_cli_refs(thread_id, specs, provider_name: str, model: str) -> None:
    """Attach each `--ref <thread>` to `thread_id` (§21c, M21).

    Reports every outcome and refuses none of the session: a mistyped id or a
    reference past the cap is worth saying out loud, and is not a reason to
    decline to start the conversation the user asked for.

    Goes through core.loop.attach_ref, the same writer the TUI's /ref uses, so
    the two shells cannot disagree about the cap or the stored shape.
    """
    from core.memory import ConversationMemory

    memory = ConversationMemory(thread_id=thread_id)
    for spec in specs:
        try:
            source = UUID(str(spec).strip())
        except ValueError:
            print(f"[--ref: not a thread id: {spec!r}]")
            continue
        if source == thread_id:
            print("[--ref: that is this thread; skipped]")
            continue
        try:
            # #171's label and the shared writer, through the helper /ref
            # uses too (§89).
            _ok, message = attach_summary(memory, source, model,
                                          provider_name)
        except Exception as e:  # noqa: BLE001 -- a failed reference must not
            # stop the session from starting.
            logger.warning("Could not summarise thread %s: %s", source, e)
            print(f"[--ref: could not summarise {source}: "
                  f"{ansi.for_display(e)}]")
            continue
        print(f"[--ref: {ansi.for_display(message)}]")


def build_chat_authorization():
    """Authorization for a CLI chat turn: nobody granted anything, but
    someone is here to ask (ROADMAP_v2 §21b, M16).

    WHAT THIS CHANGES, named rather than discovered. §13 does not merely
    DENY an approval-gated tool where nothing can answer -- it stops
    advertising it. So until now CLI chat could not see `shell`,
    `spawn_subagent`, `remember`, or any MCP tool at all. A provider makes
    all of them advertised and promptable, which is what the TUI has always
    done and is the intended outcome; it is also a real change to the
    default shell's posture, larger than the one tool §21b needed it for.

    A RunAuthorization with an empty grant set rather than a second
    channel parameter on run_agent_conversation: the bundle already
    threads through _authorization_kwargs, and a second spelling of the
    same argument is what that function exists to prevent.

    None on a non-tty, matching build_review_consent. A piped run has
    nobody to ask, so it stays headless and behaves exactly as before --
    which also means `remember` cannot fire there, per D26's consequence 1.
    """
    if not _stdin_is_terminal():
        return None

    from core.approval import RunAuthorization

    return RunAuthorization(provider=build_attended_provider(
        honour_run_scope=True))


def _pick_tools_to_grant(offered) -> set:
    """One y/N per tool, showing what each one says it does.

    Per-tool rather than one prompt for the set (R1): the harness cannot
    tell a read-only tool from one that writes or sends -- MCP exposes no
    such metadata -- so the description and the individual choice are the
    entire substance of informed consent here.
    """
    print("\nThese tools need approval, which nothing can give during an "
          "unattended run.")
    print("Granting one authorises it for THIS RUN ONLY. Nothing is saved.\n")
    granted = set()
    for name, description in offered:
        # ONE SCRUBBER PER TOOL, because each tool is its own question.
        # Both strings are third-party: `candidates()` exists for MCP
        # tools, and its own docstring says the description IS the whole
        # of informed consent here -- which is what makes an escape in it
        # worse than an escape in an approval headline, not better.
        visible = _Visible()
        print(f"  {visible(name)}")
        if description:
            print(f"      {visible(description)}")
        visible.warn()
        if _ask(f"  Grant {visible(name)} for this run? [y/N]: ").strip().lower() in ("y", "yes"):
            granted.add(name)
        print()
    return granted


def _activity_figure(n, unit: str) -> str:
    """One of the activity line's figures: `12k chars`, `640 chars`."""
    return (f"{n // 1000}k {unit}" if n >= 1000 else f"{n} {unit}")


def _activity_line(event) -> str:
    """What `pass_activity` prints: output, then thinking, each only when
    there is some (ROADMAP_v3 §108, PW1)."""
    parts = []
    if event.chars:
        parts.append(_activity_figure(event.chars, "chars"))
    if getattr(event, "thinking", None):
        parts.append(_activity_figure(event.thinking, "thought"))
    return "     .. " + " \u00b7 ".join(parts or ["0 chars"])


class _ModelWait:
    """Says how long a research pass has waited on the model (ROADMAP_v3
    §108, the owner's choice for the CLI), and since §102 (MW3) a chat
    turn: `kind` says which runs it reads.

    A THREAD, because nothing else can speak then. While a call is out the
    pipeline is blocked in the read, so the loop over its events prints
    nothing until a byte arrives; the panel's `waiting 1m05s` has no event
    to hang on. This reads the pass's live record (`core/live_runs.py`)
    every `POLL_S`, and prints once the pass has gone `FIRST_S` with
    nothing arriving and again every `EVERY_S` after, so an hour's stall is
    a dozen lines and not seven hundred.

    WAITING ON THE MODEL ONLY: a call with no byte yet, or a stream whose
    last byte was that long ago. A tool that runs long already printed its
    `>` line, and says nothing new by being slow.

    `check()` is the whole decision and is called directly by the tests;
    the thread only calls it on a timer.
    """

    POLL_S = 5.0
    FIRST_S = 60.0
    EVERY_S = 300.0

    def __init__(self, registry=None, out=None, kind=None) -> None:
        self._registry = registry if registry is not None else live_runs.runs
        self._out = out if out is not None else (
            lambda line: print(line, flush=True))
        self._kind = (kind if kind is not None
                      else storage.THREAD_KIND_RESEARCH_PASS)
        self._stop = threading.Event()
        self._thread = None
        # The stall being reported: (thread, step, phase), where it began,
        # and how many lines it has had.
        self._episode = None
        self._began = None
        self._lines = 0

    def check(self) -> None:
        snap = self._registry.latest(self._kind)
        if snap is None or snap.phase not in (live_runs.WAITING,
                                              live_runs.STREAMING):
            self._episode = None
            return
        began = snap.read_at - snap.phase_for
        episode = (snap.thread_id, snap.step, snap.phase)
        if (episode != self._episode or self._began is None
                or abs(began - self._began) > 1.0):
            self._episode, self._began, self._lines = episode, began, 0
        due = self.FIRST_S + self._lines * self.EVERY_S
        if snap.phase_for >= due:
            self._lines += 1
            self._out(f"     .. waiting {live_runs.duration(snap.phase_for)}"
                      f" for the model")

    def _loop(self) -> None:
        while not self._stop.wait(self.POLL_S):
            try:
                self.check()
            except Exception:  # noqa: BLE001 -- display must not end a run
                logger.warning("Could not check the pass's wait.",
                               exc_info=True)

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._loop, name="venastine-model-wait", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self.POLL_S + 1)


def _print_research_event(event) -> None:
    """Print one PipelineEvent as the CLI shows a research run: shared by
    `run_research` and a study's cells (ROADMAP_v3 §115, ME3), so a study
    prints exactly as the runs it is made of. The kinds the caller reads
    for itself -- the run's id and the finished run -- print nothing
    here, nor does a study's `study_cell`, whose trace line follows it."""
    if event.kind == "pass_start":
        print(f"-> {ansi.for_display(event.pass_id)}", flush=True)
    elif event.kind == "pass_complete" and event.ok is False:
        # E14/#115, L6's both-shells rule. Deliberately prints
        # nothing: the CLI's narrative for this failure is the
        # trace_line below ("ensemble candidate on X failed --
        # skipped"), which arrives beside it, and a second line
        # would say everything twice. This event's capability is
        # the TUI sidebar resolving its row; the branch exists so
        # that is a decision rather than an omission.
        pass
    elif event.kind == "stage":
        # Same column as a pass, different marker: a stage that
        # made no model call is done the moment it is announced,
        # so an arrow promising something is starting would be
        # wrong.
        print(f".. {ansi.for_display(event.pass_id)}", flush=True)
    elif event.kind == "tool_call":
        detail = (f"  {ansi.for_display(event.text)}"
                  if event.text else "")
        print(f"     > {ansi.for_display(event.tool)}{detail}",
              flush=True)
    elif event.kind == "tool_result" and not event.ok:
        # Successful results print nothing: one line per call is
        # already the volume, and "it worked" is what the absence
        # of a failure line says.
        print(f"     x {ansi.for_display(event.tool)}  "
              f"{ansi.for_display(event.text)}", flush=True)
    elif event.kind == "pass_activity":
        # For the passes that call no tools at all -- Pass 1 and
        # final synthesis -- this is the only sign of life
        # between the start line and the end line, and those are
        # the two longest passes in the run.
        #
        # §108 (PW1): with the pass's thinking beside it, its own
        # figure, so a pass that only thinks is not silent.
        print(_activity_line(event), flush=True)
    elif event.kind == "trace_line":
        print(f"- {ansi.for_display(event.text)}", flush=True)


def run_research(
    query: str,
    provider_name: str,
    model: str,
    ensemble_mode: bool | None = None,
    ensemble_n: int | None = None,
    authorization=None,
    review=None,
    subagent_review=None,
    effort: str | None = None,
    resume=None,
    ask=None,
    unattended: bool = False,
    scout: bool = False,
) -> None:
    """Run the full deep-research pipeline, write artifacts to disk,
    and print the results. ensemble_mode/ensemble_n come from
    settings.json (§14); None means the pipeline falls back to the
    config.yaml defaults. authorization (§25) comes from
    build_research_authorization(); None means no gated tool is reachable,
    which is the behaviour every research run had before §25.

    review (§20) comes from build_review_consent(); None means the review
    may still run but applies nothing (V6). subagent_review is whether it
    runs at all -- separate, because --review on a piped run has no
    consent object and must still report.

    effort (batch 25, #139) is the resolved level from resolve_effort();
    it reaches every pass and the reviewer, and is printed in the header.

    §22: the pipeline is ITERATED, not called, so a run that takes many
    minutes says what it is doing while it does it. The CLI is where that
    matters most -- it is the shell an unattended run is usually launched
    from, and it had nothing at all to show until the run ended.

    resume (ROADMAP_v3 §98) is a run id, or the start of one, to pick up
    instead of starting `query`. A run that fails, this time or that one,
    ends with the command that resumes it, because the id is otherwise
    printed only by a run that completed.

    scout (ROADMAP_v3 §113, WT2) runs Pass 0 and Pass 1 only and prints, as
    its report, what the draft could not read and how to resume it."""
    from core.reasoning.annotated_draft import shown_report
    from core.reasoning.orchestrator import stream_deep_research_pipeline
    from core.reasoning.output_writer import write_run_artifacts
    from core.reasoning.resume import ResumeRefused, find_run

    run_id = None
    if resume is not None:
        try:
            run_id = find_run(resume)
        except ResumeRefused as e:
            print(f"Cannot resume {ansi.for_display(resume)}: "
                  f"{ansi.for_display(e)}.")
            raise SystemExit(1) from None
        print(f"Resuming research run {run_id}")
    elif scout:
        print(f"Scouting: Pass 0 and Pass 1 on {query!r}, then the list of "
              f"sources the draft could not read")
    else:
        print(f"Running deep-research pipeline on: {query!r}")
    print(f"Provider: {provider_name} | Model: {model} | "
          f"Effort: {effort or 'auto'}\n")

    run = None
    # ROADMAP_v3 §108. Stopped in the `finally` below, however the run ends.
    waiting = _ModelWait()
    waiting.start()
    try:
        for event in stream_deep_research_pipeline(
            user_query=query, model=model, provider_name=provider_name,
            ensemble_mode=ensemble_mode, ensemble_n=ensemble_n,
            authorization=authorization, review=review,
            subagent_review=subagent_review, effort=effort,
            resume=run_id, ask=ask, unattended=unattended, scout=scout,
        ):
            # §26: tool calls and code stages print here too. The CLI is
            # the shell an unattended run is launched from, so a
            # capability visible only in the TUI is the split this
            # project keeps warning about -- and it is the CLI that goes
            # silent for minutes inside a tool-heavy pass.
            # Every field of an event that carries TEXT carries a
            # model's or a tool's (batch 152): a pass id is composed
            # here, a tool name can be a server's, and `event.text` is a
            # trace
            # line, a tool argument digest or a tool's own error.
            _print_research_event(event)
            if event.kind == "run_started":
                # §98. Kept, not printed: the id is what the failure line
                # below needs, and a completed run prints it at the end.
                run_id = event.text
            elif event.kind == "run_complete":
                run = event.run
        if run is None:
            # Same contract as run_pipeline_to_completion's RuntimeError:
            # a generator that ended without its terminal event has a bug,
            # and carrying on would fail later on a None run instead.
            raise RuntimeError(
                "Pipeline generator completed without yielding a "
                "run_complete event")
    except ResumeRefused as e:
        # §98. Refused before anything changed, so this is not a pipeline
        # failure and the run keeps the status it had.
        print(f"\nCannot resume run {run_id}: {ansi.for_display(e)}.")
        raise SystemExit(1) from None
    except Exception as e:
        logger.exception("Research pipeline failed")
        print(f"\nPipeline failed: {ansi.for_display(e)}")
        if run_id:
            print(f"Completed passes are kept. Resume the run where it "
                  f"stopped with: venastine --resume {run_id}")
        else:
            print("If any partial results were persisted, they can be "
                  "inspected via the database.")
        raise SystemExit(1)
    finally:
        waiting.stop()

    output_dir = None
    try:
        output_dir = write_run_artifacts(run)
    except Exception as e:
        logger.exception("Could not write artifacts")
        print("\n[Warning: could not write artifacts: "
              f"{ansi.for_display(e)}]")

    # §22: no "--- Trace ---" block here any more. Every line was printed
    # as it happened, above; reprinting them would show the whole run
    # twice, with the second copy looking like a different artifact.
    print("\n--- Report ---")
    # §110 (AD2): the annotated draft under report_style: draft-first.
    print(ansi.for_display(shown_report(run)))

    if run.run_id:
        print(f"\n[run id: {run.run_id}]")
    if output_dir:
        print(f"Full artifacts written to: {output_dir}")


def run_study_data(arguments, held_out: bool = False,
                   sample: int | None = None) -> int:
    """`--study status|packet|grades|results` (ROADMAP_v3 §115, ME3): the
    study's record, and for a pipeline cell the run store. 0, or 1 with the
    reason on stderr."""
    from core.reasoning import study

    try:
        report = study.act(arguments, held_out=held_out, sample=sample)
    except study.StudyError as e:
        print(f"Study: {ansi.for_display(e)}", file=sys.stderr)
        return 1
    print("\n".join(ansi.for_display(line) for line in report.splitlines()))
    return 0


def run_study(case_file: str, provider_name: str, model: str, *,
              ensemble_mode=None, ensemble_n=None, effort=None) -> int:
    """`--study run <case-file>` (ROADMAP_v3 §115, ME3): every cell not yet
    complete, printed as a research run prints. A cell that fails stops the
    study, and the same command goes on from it."""
    from core.reasoning import study, study_run

    try:
        st = study.load(case_file)
    except study.StudyError as e:
        print(f"Study: {ansi.for_display(e)}", file=sys.stderr)
        return 1
    print(f"Running study {ansi.for_display(st.name)} from "
          f"{ansi.for_display(str(st.path))}")
    print(f"Provider: {provider_name} | Model: {model} | "
          f"Effort: {effort or 'auto'} (agent cells use their pipeline "
          "run's)\n")
    return _print_study(
        study_run.run(st, provider_name=provider_name, model=model,
                      effort=effort, ensemble_mode=ensemble_mode,
                      ensemble_n=ensemble_n),
        "Its record keeps every finished cell, and a stopped pipeline "
        "cell resumes where it stopped. Go on with: venastine --study "
        f"run {_as_typed(case_file)}")


def run_study_judge(case_file: str, *, held_out: bool = False) -> int:
    """`--study judge <case-file>` (ROADMAP_v3 §115, ME18-ME20): the model
    the case file names grades the study's answers, one call each. Not the
    session's provider or model, which this neither uses nor shows."""
    from core.reasoning import study, study_judge

    try:
        st = study.load(case_file)
    except study.StudyError as e:
        print(f"Study: {ansi.for_display(e)}", file=sys.stderr)
        return 1
    print(f"Grading study {ansi.for_display(st.name)} from "
          f"{ansi.for_display(str(st.path))}\n")
    return _print_study(
        study_judge.run(st, held_out=held_out),
        "Its record keeps every answer graded. Go on with: venastine "
        f"--study judge {_as_typed(case_file)}"
        + (" --held-out" if held_out else ""))


def _as_typed(path: str) -> str:
    """A path as a shell takes it back in a command: one with a space in it
    is one argument only inside double quotes."""
    text = ansi.for_display(path)
    return f'"{text}"' if any(c.isspace() for c in text) else text


def _print_study(events, go_on: str) -> int:
    """A study's events printed as a research run's are, and the exit code.
    `go_on` is what to say when one failed: what was kept, and the command
    that goes on from it."""
    from core.reasoning import study

    waiting = _ModelWait()
    waiting.start()
    try:
        for event in events:
            _print_research_event(event)
    except study.StudyError as e:
        print(f"Study: {ansi.for_display(e)}", file=sys.stderr)
        return 1
    except Exception as e:
        logger.exception("Study failed")
        print(f"\nThe study stopped: {ansi.for_display(e)}")
        print(go_on)
        return 1
    finally:
        waiting.stop()
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Builds the CLI argument parser. Separated from main() so tests
    can exercise argument parsing without side effects.

    That was true of this function and false of everything around it
    until §29 (N7): there WAS no main(), so the startup sequence this
    sentence implies is testable sat under `if __name__` and no test
    could reach any of it. See main()."""
    from config_update import package_version

    parser = argparse.ArgumentParser(
        description="Venastine Research Harness — interactive CLI",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"venastine {package_version() or 'unknown'}",
    )
    parser.add_argument(
        "query",
        nargs="?",
        default=None,
        help="Research query (required for --mode research). "
             "In chat mode, if given, sent as the first message.",
    )
    parser.add_argument(
        "--thread",
        type=_uuid_type,
        default=None,
        metavar="UUID",
        help="Resume an existing conversation thread by its UUID.",
    )
    # ROADMAP_v3 §49 slice 5a. A flag rather than a subcommand, matching
    # --memories/--forget, which are the other data-only commands that run
    # no model call: this parser has no subparsers at the top level and
    # adding one for this would reshape every existing invocation.
    parser.add_argument(
        "--secrets",
        nargs="+",
        default=None,
        metavar="ARG",
        help="Manage the harness-held secret store and exit: "
             "status | list | set <name> | delete <name>. Values are "
             "typed at a masked prompt, never given on the command line "
             "-- an argv is visible to every process on the machine and "
             "lands in your shell history.",
    )
    # ROADMAP_v3 §149 (ST10). --secrets' shape: a flag with a verb, and every
    # secret typed at a masked prompt on the one stdin reader, never argv.
    parser.add_argument(
        "--ssh",
        nargs="+",
        default=None,
        metavar="ARG",
        help="Manage SSH targets and exit: list | use NAME | add | edit "
             "NAME | delete NAME. add and edit ask their questions at a "
             "terminal and the secrets at masked prompts, never on the "
             "command line. In the TUI this is /ssh.",
    )
    parser.add_argument(
        "--ssh-target",
        default=None,
        metavar="NAME",
        help="Send SSH commands to the saved target NAME for this launch "
             "only, without remembering it; ssh_commands must be on. "
             "--ssh use NAME (or /ssh use NAME in the TUI) remembers one.",
    )
    parser.add_argument(
        "--mode",
        choices=["chat", "research"],
        default="chat",
        # ROADMAP_v3 §116 (QA1): where the guide to asking is, named where
        # a research run is chosen.
        help="chat (default) or research (deep-research pipeline). How to "
             f"ask it a question that works well: {question_guide.GUIDE}",
    )
    # Defaults are None so that after parsing we can tell an explicit
    # CLI choice from argparse fill-in; resolution happens in main via
    # resolve_runtime_defaults (CLI > settings.json > config.yaml).
    parser.add_argument(
        "--provider",
        default=None,
        help=f"LLM provider name (default: settings.json, else "
             f"{DEFAULT_PROVIDER}).",
    )
    parser.add_argument(
        "--model",
        default=None,
        help=f"Model name (default: settings.json, else "
             f"{config.MODEL_NAME}).",
    )
    # Batch 25 (#139). A free string, not choices=: the vocabulary lives at
    # effort_for(), which validates against the RECEIVING model (a static
    # argparse list would reject a level a custom endpoint accepts and
    # accept one it does not). "auto" is the explicit off switch -- it
    # clears even a settings.json level, which matters now that
    # config.DEFAULT_EFFORT defaults to "high". Resolution in main via
    # resolve_effort, same mechanism as provider/model.
    parser.add_argument(
        "--effort",
        default=None,
        metavar="LEVEL",
        help="Reasoning effort for chat AND research (typically "
             "low|medium|high; 'auto' sends none). Default: settings.json "
             "'effort' key, else effort in config.yaml.",
    )
    # ROADMAP_v2 §25. TWO flags onto ONE dest, in a mutually exclusive
    # group, rather than a single nargs="?" flag with an optional value.
    # nargs="?" reads the NEXT TOKEN as its value when one is present, so
    #     --mode research --grant-tools "what is entropy"
    # consumed the query as the grant list and then failed with "--mode
    # research requires a positional query argument" -- an error about the
    # wrong thing entirely, on the documented spelling of the common case.
    #
    # Absent means no grants, which is what every invocation before §25 did
    # and still does: no prompt appears unless one is asked for.
    #
    # NOT persistable: a settings.json equivalent would turn a per-run
    # decision into standing authorization, carried by any repo you clone
    # (R12). The MODE is persistable precisely because it can only ever ADD
    # prompts, where a grant list can only ever remove them.
    grant = parser.add_mutually_exclusive_group()
    grant.add_argument(
        "--grant",
        dest="grant_tools",
        action="store_const",
        const=GRANT_PICKER,
        default=None,
        help="Research mode: pick approval-gated tools to authorise for "
             "this run, interactively. Needs a terminal. Never persisted.",
    )
    grant.add_argument(
        "--grant-tools",
        dest="grant_tools",
        default=None,
        metavar="NAMES",
        help="Research mode: authorise exactly these approval-gated tools "
             "(comma-separated) for this run. Works without a terminal. "
             "Never persisted.",
    )
    # R9/R12. Default None so settings.json can supply it and an explicit
    # flag still wins (§14's CLI > settings.json > config.yaml precedence,
    # which only works because argparse defaults stay None).
    #
    # The MODE is persistable where the grant list is not, and the
    # asymmetry is the point: a persisted mode can only ever ADD prompts,
    # so a hostile settings.json makes your runs more annoying and never
    # more permissive. A persisted grant list could only ever remove them.
    parser.add_argument(
        "--attended",
        dest="attended",
        action="store_const",
        const=True,
        default=None,
        help="Research mode: ask about every approval-gated call as it "
             "happens, instead of hiding those tools. Combines with "
             "--grant, which covers the tools you do not want asked about.",
    )
    # ROADMAP_v3 §113. Nothing in the run asks: gated tools hidden, review
    # findings recorded and not applied, the sources questions recorded
    # and skipped. Refused with --attended, which asks about every call.
    parser.add_argument(
        "--unattended",
        dest="unattended",
        action="store_const",
        const=True,
        default=None,
        help="Research mode: ask nothing during the run. Gated tools are "
             "hidden, review findings are recorded and not applied, and "
             "the questions about sources it could not read are skipped. "
             "Not with --attended.",
    )
    # ROADMAP_v3 §113 (WT2). A new run's mode, so not with --resume: a
    # scout's resume is the rest of the run.
    parser.add_argument(
        "--scout",
        dest="scout",
        action="store_true",
        help="Research mode: run Pass 0 and Pass 1 only, and end on the "
             "list of sources the draft could not read, with the folder to "
             "put them in. Resume the run with --resume when you have them. "
             "Not with --resume.",
    )
    # §20 (D9). Same None-default precedence as --attended, and for the
    # same reason: the MODE is persistable, so settings.json can turn the
    # review on and an explicit flag still wins either way. --no-review
    # exists because a persisted `true` otherwise has no per-run escape.
    review_group = parser.add_mutually_exclusive_group()
    review_group.add_argument(
        "--review",
        dest="review",
        action="store_const",
        const=True,
        default=None,
        help="Research mode: after the pipeline finishes, have a reviewer "
             "agent check its claims and report, and offer each proposed "
             "correction for you to accept, reject or refine. Nothing is "
             "changed without your say-so.",
    )
    review_group.add_argument(
        "--no-review",
        dest="review",
        action="store_const",
        const=False,
        help="Research mode: skip the post-pipeline review even if "
             "settings.json or config.yaml turns it on.",
    )
    # ROADMAP_v3 §98. An optional value, which is safe here where --grant
    # was not: a resumed run takes no query, so there is no next token for
    # it to swallow by mistake. Bare, it lists the runs it could take.
    parser.add_argument(
        "--resume",
        nargs="?",
        const=RESUME_LIST,
        default=None,
        metavar="RUN_ID",
        help="Research mode: pick a failed or abandoned run up where it "
             "stopped -- completed passes are not run again. Give the run "
             "id (its first eight characters are enough); with no id, list "
             "the runs that can be resumed. Implies --mode research and "
             "takes the usual --grant/--attended/--review flags.",
    )
    parser.add_argument(
        "--tui",
        action="store_true",
        help="Launch the Textual TUI (ROADMAP_v2 §16) instead of the "
             "line-based CLI. The CLI remains the default and is a "
             "permanent fallback (D12) -- it is never removed.",
    )
    run_inspection = parser.add_mutually_exclusive_group()
    run_inspection.add_argument(
        "--compare-runs", nargs="+", metavar="RUN_ID",
        help="Compare claims and confidence tiers across completed research runs with the configured embedder.",
    )
    run_inspection.add_argument(
        "--research-settings", metavar="RUN_ID",
        help="Print the settings history of a stored research run and exit.",
    )
    run_inspection.add_argument(
        "--sweep-constants", nargs="*", metavar="RUN_ID",
        help="Move each confidence constant alone over the claims of completed "
             "research runs (every completed run if none is named) and count "
             "the tiers that change; no model call.",
    )
    run_inspection.add_argument(
        "--model-table", action="store_true",
        help="Print how each research setup (model, effort, critic, "
             "ensemble) has done in the runs stored on this machine, and "
             "exit; nothing is sent.",
    )
    # ROADMAP_v3 §115 (ME3). A study: the user's case file, each case run
    # under the pipeline and the agent baseline(s), graded blind. One flag
    # with an action, as --secrets takes one: `run` and `judge` make model
    # calls, the other four read and write the study's record only.
    parser.add_argument(
        "--study", nargs="+", metavar="ARG",
        help="Run or grade a study (docs/STUDIES.md) and exit: "
             "run <case-file> | status <case-file> | judge <case-file> | "
             "packet <case-file> | grades <case-file> <grades.csv> | "
             "results <case-file>.",
    )
    parser.add_argument(
        "--held-out", action="store_true",
        help="With --study judge, packet or results, include the cases the "
             "case file holds out; each such showing is recorded.",
    )
    parser.add_argument(
        "--sample", type=int, metavar="N",
        help="With --study packet, put N of the questions that are ready in "
             "it, chosen at random, for a person to grade beside a model.",
    )
    parser.add_argument(
        "--same-config", action="store_true",
        help="With --compare-runs, confirm matching settings for runs with incomplete settings history.",
    )
    parser.add_argument(
        "--allow-embedding", action="store_true",
        help="With --compare-runs, confirm sending claims if the recorded embedder differs or is unknown.",
    )
    parser.add_argument(
        "--min-similarity", type=float, metavar="COSINE",
        help="With --compare-runs, override the minimum claim cosine similarity (default 0.85).",
    )
    parser.add_argument(
        "--trust-project",
        action="store_true",
        help="Grant workspace trust (D17) for the current directory's "
             ".venastine/ content -- intended for scripts/CI where the "
             "interactive prompt is unavailable.",
    )
    # ROADMAP_v3 §141 (CP3). Both shells: the preset is written into
    # config.yaml before anything reads the posture, this launch runs on it,
    # and later launches keep it. Choices from the schema, never retyped.
    parser.add_argument(
        "--preset",
        choices=config_schema.PRESET_NAMES,
        default=None,
        help="Apply a preset to config.yaml's security and tool keys, and "
             "keep it: 'hardened' turns on every protection that ships off "
             "and asks before every shell command, write and edit; "
             "'permissive' turns on read, write, edit and shell; 'default' "
             "puts the shipped values back. Editing one of those keys "
             "afterwards makes the config custom.",
    )
    # ROADMAP_v2 §21b (M15). Flags because the CLI had no slash-command
    # layer then -- and they exist for the CLI specifically because M16
    # makes a CLI-only user able to WRITE a durable memory, and they would
    # otherwise have no way to remove one. ROADMAP_v3 §89 added /memories
    # and /forget mid-chat; the flags stay for a scripted run, and both
    # print through cli_commands, so they cannot list two ways.
    parser.add_argument(
        "--memories",
        action="store_true",
        help="List durable memories visible from this directory and exit "
             "(ROADMAP_v2 §21b).",
    )
    parser.add_argument(
        "--forget",
        metavar="ID",
        help="Delete one durable memory by id (see --memories) and exit.",
    )
    # ROADMAP_v2 §21c (M21). Flags for the reason --memories is a flag. M21's
    # accepted limit -- a CLI user attaches a reference only at LAUNCH -- was
    # lifted by ROADMAP_v3 §89's /summary and /ref; the flags stay for a
    # scripted run, and --ref attaches through the helper /ref uses.
    parser.add_argument(
        "--summary",
        metavar="THREAD",
        nargs="?",
        const="",
        help="Print a thread's distilled summary and exit (ROADMAP_v2 §21c). "
             "Defaults to the thread given by --thread.",
    )
    parser.add_argument(
        "--ref",
        metavar="THREAD",
        action="append",
        help="Attach another thread's summary to this session as context. "
             "Repeatable, up to max_injected_refs in config.yaml.",
    )
    # ROADMAP_v2 §24. A flag for M21's reason, and the two kind flags exist
    # so a piped run can skip the question rather than being refused.
    parser.add_argument(
        "--init",
        action="store_true",
        help="Generate this project's documentation set -- a root AGENTS.md "
             "plus the stubs it links -- and exit.",
    )
    parser.add_argument(
        "--software-project",
        action="store_true",
        help="With --init: scaffold the software document set without asking.",
    )
    parser.add_argument(
        "--research-project",
        action="store_true",
        help="With --init: scaffold the research document set without asking.",
    )
    # §24 I17. Spelled out for the same reason as the two above: a bare
    # `--config` at top level reads as "the path to a config file", which
    # is not what it does.
    parser.add_argument(
        "--project-config",
        action="store_true",
        help="With --init: create .venastine/settings.json and mcp.json "
             "with default values, plus the agents/ and skills/ "
             "directories. On its own -- with neither --software-project "
             "nor --research-project -- it is the whole command, and runs "
             "no model call.",
    )
    # The benchmark runner's (bench/). Chat mode only for now: a research
    # run keeps its own totals in its record (§108, PW5).
    parser.add_argument(
        "--usage-json",
        metavar="PATH",
        help="Chat mode: when the run ends, write its token counts, by "
             "source and model as /usage shows them, to PATH as JSON. "
             "PATH must not exist yet.",
    )
    # ROADMAP_v3 §109 (LC1, LC5, LC6). Read-only launch preview: prints the
    # resolved settings, posture, provider flags, tool permissions and sandbox
    # without prompting, creating app.db, connecting MCP or calling any model.
    parser.add_argument(
        "--doctor",
        action="store_true",
        help="Print the resolved launch, posture, provider flags, tool "
             "permissions and sandbox state, then exit. Accepts read-only "
             "launch-preview flags (--provider, --model, --effort, --mode, "
             "--attended/--unattended, --review/--no-review, --grant/"
             "--grant-tools, --scout, --ssh-target); refuses --tui, mutating "
             "flags and other standalone commands.",
    )
    # ROADMAP_v4 §178 (GI2, GI19).
    parser.add_argument(
        "--setup",
        action="store_true",
        help="Open the guided installer: Quick setup asks for a provider and "
             "a model, Full setup walks through every group of settings. "
             "Needs a terminal.",
    )
    parser.add_argument(
        "--set",
        dest="set_values",
        metavar="NAME=VALUE",
        action="append",
        help="Write a setting to config.yaml and exit, for a server or a "
             "Dockerfile. Repeatable: all of them are written, or none. "
             "Values are typed as after /config. A setting that decides what "
             "the harness may do is refused; --preset sets those.",
    )
    return parser


def resolve_runtime_defaults(args, settings: dict) -> tuple[str, str]:
    """Provider/model precedence: explicit CLI flag > settings.json
    (trusted project tier already beat user tier inside the loader) >
    config.yaml's values."""
    provider = args.provider or settings.get("default_provider") or DEFAULT_PROVIDER
    model = args.model or settings.get("default_model") or config.MODEL_NAME
    return provider, model


def resolve_effort(args, settings: dict) -> str | None:
    """Batch 25 (#139). Effort precedence: --effort > settings.json
    top-level 'effort' > config.DEFAULT_EFFORT.

    Same mechanism as resolve_attended/resolve_review: it only works
    because the argparse default is None, so "flag absent" is
    distinguishable from "flag given".

    'auto' is the explicit OFF switch at either layer: with
    DEFAULT_EFFORT now "high", a user who wants the pre-batch behaviour
    says --effort auto and gets exactly None. A settings.json "auto"
    clears too; JSON null cannot be distinguished from an absent key via
    .get(), so null falls through to the next layer by design."""
    raw = args.effort if args.effort is not None else settings.get("effort")
    if raw is None:
        return config.DEFAULT_EFFORT
    return None if raw == "auto" else raw


def resolve_attended(args, settings: dict) -> bool:
    """§25 R12. --attended > settings.json research.approval_mode > off.

    Same precedence and the same mechanism as provider/model: it only
    works because the argparse default is None, so "flag absent" is
    distinguishable from "flag given as false"."""
    if args.attended is not None:
        return bool(args.attended)
    mode = settings.get("research", {}).get("approval_mode")
    return (mode or config.RESEARCH_APPROVAL_MODE) == "attended"


def resolve_review(args, settings: dict) -> bool:
    """§20 (D9). --review/--no-review > settings.json
    research.subagent_review > config.SUBAGENT_REVIEW.

    Same mechanism as resolve_attended: it only works because the argparse
    default is None, so "flag absent" stays distinguishable from "flag
    given as false" -- and --no-review has to be able to beat a persisted
    true, or a project setting could not be escaped for one run."""
    if args.review is not None:
        return bool(args.review)
    persisted = settings.get("research", {}).get("subagent_review")
    if persisted is not None:
        return bool(persisted)
    return bool(config.SUBAGENT_REVIEW)


def _prompt_review_decision(reader, finding, round_index,
                            timeout=_DEFAULT_TIMEOUT):
    """Put one proposed correction to the terminal. (decision, notes).

    Extracted from build_review_consent so the review-only channel and the
    general one can share it -- §23's whole point is that there is one way
    to ask, and two copies of the prompt would be the same divergence one
    layer up.

    `timeout` follows N2: the caller's channel owns the deadline. It
    defaults to the attended one because both of this function's callers
    are mid-run, and a review nobody is watching has to degrade rather
    than wait.
    """
    if timeout is _DEFAULT_TIMEOUT:
        timeout = config.ATTENDED_APPROVAL_TIMEOUT_S
    # Every field here is the reviewing model's own text (batch 152).
    visible = _Visible()
    kind = visible(finding.get("kind"))
    target = visible(finding.get("claim_id") or "the report")
    print(f"\n[review] {kind} correction to {target} "
          f"(severity: {visible(finding.get('severity', 'unknown'))})")
    print(f"  why: {visible(finding.get('reason', '(no reason given)'))}")
    print(f"  proposed: {visible(finding.get('proposed'))}")
    if round_index:
        print(f"  (refinement {round_index} of "
              f"{config.MAX_REVIEW_REFINEMENTS})")
    clock = f" ({timeout}s)" if timeout else ""
    visible.warn()
    answer = reader.ask(
        "  [a]ccept / [r]eject / [f] refine <note> / [!] reject the "
        f"rest{clock}: ", timeout)
    if answer is None:
        # Same direction as an unanswered approval prompt: declining is
        # safe and continuing is useful, so walking away from a review
        # degrades it rather than wedging the run.
        print("  [no answer — rejected; the review continues]")
        return ("reject", "")
    answer = answer.strip()
    head, _, note = answer.partition(" ")
    head = head.lower()
    if head in ("a", "accept"):
        return ("accept", "")
    if head in ("f", "refine"):
        return ("refine", note.strip())
    if head in ("!", "reject-all"):
        return ("reject_all", "")
    return ("reject", "")


def build_sources_channel():
    """The channel a research run asks about the sources it could not read
    through (ROADMAP_v3 §113, WT5), or None when stdin is not a terminal --
    build_review_consent's rule: a piped run has nobody to ask, so it
    records the question and goes on."""
    if not _stdin_is_terminal():
        return None
    return build_attended_provider()


def resolve_unattended(args, settings: dict) -> bool:
    """ROADMAP_v3 §113. --attended > --unattended > settings.json
    research.unattended > config.yaml research_unattended.

    An explicit --attended outranks a PERSISTED unattended (the two flags
    together are refused at parse time). A persisted unattended removes
    prompts, which a persisted mode otherwise never does -- and it is safe
    to, because every prompt it removes is answered with its declining
    default: a gated tool hidden, a review finding not applied, a source
    gone without."""
    if args.attended:
        return False
    if args.unattended:
        return True
    persisted = settings.get("research", {}).get("unattended")
    if persisted is not None:
        return bool(persisted)
    return bool(config.RESEARCH_UNATTENDED)


def build_review_consent():
    """A ResponseChannel that asks about corrections at the terminal (§20
    V4, §23 AC1).

    A SEPARATE channel from the approval one, and deliberately so. §20
    kept "may this edit be applied?" apart from "may this call proceed?"
    because they are different questions a user can answer differently:
    `--review` without `--attended` is a legitimate combination, and one
    shared object would make it unexpressible. §23 unified the MECHANISM,
    not the two parameters.

    Returns None when stdin is not a terminal, and that is load-bearing
    rather than defensive: V6 says nothing is applied without a consent
    route, so a piped or cron-driven run is advisory BY CONSTRUCTION
    instead of by a check somewhere downstream that could be forgotten.
    Reading a decision off a pipe would also be answering on the user's
    behalf with whatever bytes happened to be there.
    """
    from core import interaction

    if not _stdin_is_terminal():
        return None

    reader = _stdin_reader()

    def ask(request):
        if request.kind != interaction.REVIEW:
            # This channel answers one kind. Anything else falls through
            # to interaction.decode's declining default rather than being
            # answered by a prompt written for a different question.
            return None
        return _prompt_review_decision(
            reader, request.payload.get("finding") or {},
            request.payload.get("round", 0))

    return interaction.ResponseChannel(ask=ask)


def _ask(prompt: str) -> str:
    """A blocking terminal read that treats EOF as an empty answer.

    Ctrl+D (Ctrl+Z on Windows) at a startup prompt raised EOFError out of
    a bare input(), giving a traceback where the default-No path was
    wanted. run_chat's loop already handles this; the one-shot startup
    prompts did not. Every caller here defaults to No, so "" declines.

    §29 (N1): goes through the one reader rather than calling input().
    Its callers all happen to run before the approval pump starts today,
    so #100 could not reach them -- but that is an ordering coincidence
    between setup_mcp and run_chat, not a property anyone stated, and it
    would break the first time a startup prompt moved.
    """
    try:
        return _stdin_reader().readline(prompt)
    except EOFError:
        print()
        return ""


def _print_project_content(summary: str) -> None:
    """The trust prompt's listing, with every control, invisible and
    reordering character in it shown as `<U+...>`, and a line saying so.

    The listing is a project's own files, shown to someone deciding whether
    to trust them, so what is printed has to be what they hold: a character
    is shown rather than removed, which is `_Visible`'s answer for text that
    is not itself the thing being judged."""
    text, controls = ansi.reveal_controls_counted(summary)
    text, invisible = ansi.reveal_invisible_counted(text)
    print(text)
    for line in (ansi.controls_revealed_line(controls),
                 ansi.characters_revealed_line(invisible)):
        if line:
            print(f"  [!] {line}")


def _ensure_workspace_trust(project_path: str, trust_flag: bool) -> None:
    """D17 one-time confirmation. Shows what would load (file list plus
    settings.json verbatim -- a project's settings can pick the provider
    and multiply pipeline cost by turning on ensemble_mode, so approval
    must be informed). Interactive y/N on a TTY; --trust-project grants for
    scripts/CI; non-TTY without the flag skips project content with a
    notice instead of hanging on input()."""
    if workspace_trust.is_trusted(project_path):
        return
    summary = config_loader.describe_project_content(project_path)
    if trust_flag:
        _print_project_content(summary)
        workspace_trust.grant_trust(project_path)
        print("Trust granted for this project.\n")
        return
    if _stdin_is_terminal():
        _print_project_content(summary)
        answer = _ask("Trust this project's .venastine/ content? [y/N]: ")
        if answer.strip().lower() in ("y", "yes"):
            workspace_trust.grant_trust(project_path)
            print("Trust granted for this project.\n")
        else:
            print("Proceeding without project-level content.\n")
    else:
        print("[notice] .venastine/ present but not trusted; skipping "
              "project-level content. Run once with --trust-project to "
              "grant trust.\n")


def load_project_config(project_path: str, trust_flag: bool) -> dict:
    """Runs the trust gate then config discovery, and reports a bad
    configuration file as one line rather than a traceback.

    The loud failure itself is deliberate and stays -- an unknown
    settings.json key must never masquerade as a setting (ROADMAP_v2 §14
    amendment 1). But the thing being reported is a typo in a file the
    user wrote, not an internal error: a stack trace ending in ValueError
    buries the one line that says which key in which file. Covers
    ValueError (unknown key, wrong type, and json.JSONDecodeError, which
    subclasses it -- so a corrupt settings.json or trusted_projects.json
    lands here too) and OSError (an unreadable AGENTS.md or config dir).
    """
    try:
        _ensure_workspace_trust(project_path, trust_flag)
        config_loader.initialize(project_path)
    except (ValueError, OSError) as e:
        # DEBUG, not exception(): the root logger's StreamHandler writes to
        # stderr, so logger.exception() here would print the very traceback
        # this function exists to replace -- the clean message would just
        # appear underneath it. At DEBUG the trace is still one
        # AGENT_LOG_LEVEL=DEBUG away when someone actually wants it.
        logger.debug("Configuration load failed", exc_info=True)
        print(f"\nConfiguration error: {e}\n", file=sys.stderr)
        raise SystemExit(1)
    return config_loader.get_settings()


def _confirm_user_level_servers(configs: dict) -> dict:
    """First-run acknowledgement for user-level MCP servers (§17, D31).

    Project-level servers are covered by D17's trust prompt. User-level
    ones have no gate at all, on the assumption you authored them -- which
    is exactly wrong when an installer or another tool appended to the
    file. Keyed by name + a hash of the entry, the same way workspace
    trust is keyed, so an edited command re-asks instead of inheriting an
    old acknowledgement.

    Returns the configs cleared to connect. Non-TTY skips rather than
    hanging on input(), matching _ensure_workspace_trust's shape.
    """
    from mcp_client import config as mcp_config

    pending = [c for c in configs.values()
               if c.tier == "user" and not mcp_config.is_known(c)]
    if not pending:
        return configs

    approved = dict(configs)
    interactive = _stdin_is_terminal()
    if not interactive:
        print("[notice] new user-level MCP server(s) present but this is not "
              "an interactive session; skipping them:", file=sys.stderr)

    for cfg in pending:
        if not interactive:
            print(f"  - {ansi.for_display(cfg.describe())}",
                  file=sys.stderr)
            approved.pop(cfg.name, None)
            continue
        visible = _Visible()
        print("\nNew MCP server in your user config:\n  "
              f"{visible(cfg.describe())}")
        visible.warn()
        answer = _ask("Connect to it? [y/N]: ")
        if answer.strip().lower() in ("y", "yes"):
            mcp_config.remember_server(cfg)
        else:
            print(f"Skipping {cfg.name}.")
            approved.pop(cfg.name, None)
    return approved


def setup_mcp(project_path: str):
    """Discover, confirm, connect and register MCP servers (§17).

    Returns the MCPClient so the caller can shut it down, or None. Never
    raises: MCP is an optional integration, and a bad server entry must
    not stop the harness from starting -- individual failures are already
    reported per server by connect_all().
    """
    client = None
    try:
        from mcp_client import config as mcp_config
        from mcp_client import registration
        from mcp_client.client import MCPClient
        from tools.registry import registry

        trusted = workspace_trust.is_trusted(project_path)
        configs = mcp_config.load_server_configs(project_path, trusted)
        if not configs:
            return None

        configs = _confirm_user_level_servers(configs)
        if not configs:
            return None

        client = MCPClient(configs)
        client.connect_all()
        names = registration.register_all(client, registry)
        if names:
            print(f"[mcp] {len(names)} tool(s) from "
                  f"{len(client.clients)} server(s).")
        for name, why in client.failures.items():
            print(f"[mcp] server {name!r} unavailable: "
                  f"{ansi.for_display(why)}", file=sys.stderr)
        return client
    except Exception as e:
        logger.debug("MCP setup failed", exc_info=True)
        print("[mcp] setup failed, continuing without MCP: "
              f"{ansi.for_display(e)}", file=sys.stderr)
        # Returning None here without unwinding is how spawned stdio
        # servers become orphans: teardown_mcp(None) is a no-op, so a
        # failure AFTER connect_all() (registration raising, a partial
        # connect timing out) left live child processes with no owner and
        # nothing left holding a reference to close them.
        from tools.registry import registry
        teardown_mcp(client, registry)
        return None


def teardown_mcp(client, registry=None) -> None:
    """Not tidiness. stdio servers are child processes THIS harness
    spawned; the MCP thread is a daemon and dies at interpreter exit
    without unwinding the exit stack, so skipping this orphans them and
    they accumulate across sessions.

    F7 (#65): the server's TOOLS leave with it -- unregister_all removes
    exactly what register_all put in, approval defaults included. This is
    the disconnect handling ARCHITECTURE.md always claimed justified
    unregister_all's idempotency; until now nothing called it. Sequencing
    lives here in the shell rather than inside client.disconnect_all()
    for the same reason §20's consent does: mcp_client owns transport,
    not registry policy.
    """
    if client is None:
        return
    try:
        client.disconnect_all()
    except Exception:
        logger.debug("MCP teardown failed", exc_info=True)
    if registry is not None:
        try:
            from mcp_client import registration
            registration.unregister_all(registry)
        except Exception:
            logger.debug("MCP unregistration failed", exc_info=True)


def _classify_legacy_threads() -> None:
    """Label pre-§27 pass threads, once per launch (§27 AC3).

    SEPARATE from create_db_and_tables' migration, deliberately.
    ensure_columns() is additive only and never backfills (§21 M7), so the
    `kind` column arrives with every existing row defaulted to 'chat' --
    including the hundreds of pass threads that made the picker unusable in
    the first place. Backfilling inside a schema migrator would put data
    policy in the one function every launch depends on.

    Idempotent by construction rather than by a marker, so a database last
    opened by an older build is still classified. Non-fatal: an unreadable
    or locked database here means a cluttered picker, which is not worth
    refusing to start over.
    """
    from core.reasoning.pipeline_storage import classify_legacy_pass_threads
    connection = engine.raw_connection()
    try:
        classify_legacy_pass_threads(connection)
    except Exception:  # noqa: BLE001
        logger.warning("Could not classify legacy threads", exc_info=True)
    finally:
        connection.close()


def _check_study_args(parser, args) -> None:
    """`--study`'s action and its arguments, and what it cannot be given
    with (ROADMAP_v3 §115, ME3). An argument error, so it exits as
    argparse's own do, before anything is set up."""
    from core.reasoning import study

    if not args.study:
        if args.held_out or args.sample is not None:
            parser.error("--held-out and --sample go with --study.")
        return
    action, rest = args.study[0], args.study[1:]
    wanted = study.ACTIONS.get(action)
    if wanted is None:
        parser.error(f"--study takes one of: {', '.join(study.ACTIONS)}.")
    if len(rest) != len(wanted):
        parser.error(f"Usage: --study {action} {' '.join(wanted)}")
    problem = study.wrong_options(action, args.held_out, args.sample)
    if problem:
        parser.error(problem)
    if (args.query or args.resume is not None or args.mode == "research"
            or args.scout or args.compare_runs or args.research_settings
            or args.sweep_constants is not None or args.model_table
            or args.memories or args.forget or args.secrets or args.ssh
            or args.summary is not None or args.init or args.project_config):
        parser.error("--study takes a case file and runs by itself.")


def _refuse_a_data_command_under_tui(parser, args) -> None:
    """`--tui` with a command that runs instead of a shell is refused, naming
    the slash command that does what was asked (ROADMAP_v3 §101, LF5).

    Before batch 278 the data command ran and `--tui` went unused without a
    word: `--tui --memories` printed the list and exited, which is the
    silence the positional-query refusal below calls a defect. Every one has
    a slash command, so the refusal can say what to type instead.

    Called straight after parse_args, unlike the other --tui refusals, and
    for a reason they do not share: these commands return before those are
    reached, so a check placed beside them would come after the command it
    refuses had already run. A combination of flags is an argument error,
    so it exits the way argparse's own do -- before the log directory, the
    database and the project's trust prompt. Checked in the order main()
    would run them, so the flag named is the one that would have run.
    """
    if not args.tui:
        return
    if args.compare_runs:
        refused, use = "--compare-runs", "use /research --compare inside the TUI"
    elif args.research_settings:
        refused, use = "--research-settings", "use /research --settings inside the TUI"
    elif args.sweep_constants is not None:
        refused, use = "--sweep-constants", "use /research --sweep inside the TUI"
    elif args.model_table:
        refused, use = "--model-table", "use /research --models inside the TUI"
    elif args.study:
        refused, use = "--study", "use /research --study inside the TUI"
    elif args.memories:
        refused, use = "--memories", "use /memories inside the TUI"
    elif args.forget:
        refused, use = "--forget", "use /forget inside the TUI"
    elif args.secrets:
        refused, use = "--secrets", "use /secrets inside the TUI"
    elif args.ssh:
        refused, use = "--ssh", "use /ssh inside the TUI"
    elif args.doctor:
        refused, use = "--doctor", "use /doctor inside the TUI"
    elif args.set_values:
        refused, use = "--set", "use /config inside the TUI"
    elif args.summary is not None:
        refused, use = "--summary", ("open the thread (--thread, or /resume "
                                     "inside the TUI) and use /summary")
    elif args.init or args.project_config:
        # The kind flags are /init's own options under shorter names. Both
        # at once is refused by run_init_command, so the spelling offers
        # the choice rather than a command /init would refuse in turn.
        if args.software_project and args.research_project:
            options = ["[--software|--research]"]
        else:
            options = [option for given, option in (
                (args.software_project, "--software"),
                (args.research_project, "--research")) if given]
        if args.project_config:
            options.append("--config")
        refused = "--init" if args.init else "--project-config"
        use = f"use {' '.join(['/init', *options])} inside the TUI"
    else:
        return
    parser.error(f"--tui does not take {refused}; {use}.")


def _check_ssh_args(parser, args) -> None:
    """`--ssh` and `--ssh-target`, checked as argument errors before
    anything runs (ROADMAP_v3 §149, ST10, ST38).

    `--ssh` runs by itself, so a target picked for a launch it does not
    make is refused rather than ignored. `--ssh-target` must name a saved
    target this build can read. A preset that turns the SSH backend off is
    refused HERE, before `--preset` writes config.yaml, since a refused
    command line writes nothing (CP9); the backend as config.yaml leaves it
    is checked once the posture is folded in.
    """
    if args.ssh and args.ssh_target is not None:
        parser.error("--ssh runs by itself; --ssh-target picks the target "
                     "for a launch that runs a shell.")
    if args.ssh_target is None:
        return
    if args.preset and config_schema.PRESETS[args.preset][
            "ssh_commands"] == "disabled":
        parser.error(f"--ssh-target picks where SSH commands go, and "
                     f"--preset {args.preset} turns the SSH backend off "
                     f"(ssh_commands).")
    import ssh_targets

    problem = ssh_targets.launch_pick_problem(args.ssh_target)
    if problem:
        parser.error(f"--ssh-target {args.ssh_target}: {problem}.")


def _check_doctor_args(parser, args) -> None:
    """`--doctor`, checked as argument errors before anything runs
    (ROADMAP_v3 §109, LC5/LC6).

    Accepts read-only launch-preview flags (`--provider`, `--model`,
    `--effort`, `--mode`, `--attended`/`--unattended`, `--review`/`--no-review`,
    `--grant`/`--grant-tools`, `--scout`, `--ssh-target`) and refuses
    mutating flags (`--preset`, `--trust-project`) and incompatible
    commands/arguments so `--doctor` never writes state or silently drops a
    flag.
    """
    if not args.doctor:
        return
    if args.preset or args.trust_project:
        bad = "--preset" if args.preset else "--trust-project"
        parser.error(f"--doctor is read-only and does not take {bad}.")
    incompatible = (
        (bool(args.query), "a positional query"),
        (args.thread is not None, "--thread"),
        (bool(args.ref), "--ref"),
        (bool(args.memories), "--memories"),
        (bool(args.forget), "--forget"),
        (bool(args.secrets), "--secrets"),
        (bool(args.ssh), "--ssh"),
        (args.summary is not None, "--summary"),
        (bool(args.init), "--init"),
        (bool(args.project_config), "--project-config"),
        (bool(args.software_project), "--software-project"),
        (bool(args.research_project), "--research-project"),
        (args.resume is not None, "--resume"),
        (bool(args.compare_runs), "--compare-runs"),
        (bool(args.research_settings), "--research-settings"),
        (args.sweep_constants is not None, "--sweep-constants"),
        (bool(args.model_table), "--model-table"),
        (bool(args.study), "--study"),
        (args.usage_json is not None, "--usage-json"),
    )
    for present, label in incompatible:
        if present:
            parser.error(f"--doctor cannot be combined with {label}.")
    if args.attended and args.unattended:
        parser.error("--attended asks about every gated call and "
                     "--unattended asks nothing; choose one.")
    if (args.grant_tools is not None or args.attended is not None
            or args.review is not None or args.unattended is not None
            or args.scout) and args.mode != "research":
        parser.error(
            "--grant/--grant-tools/--attended/--unattended/--review/--scout "
            "apply to --mode research.")


def run_doctor_command(args, project_path: str) -> int:
    """`--doctor`: read-only launch preview (ROADMAP_v3 §109, LC1/LC5/LC6).

    Runs before `create_db_and_tables()`, `load_project_config()`'s trust
    prompt, `credentials.prepare_store()`'s passphrase prompt and
    `setup_mcp()`, so it never writes `app.db`, never prompts, never starts
    an MCP server and never calls a provider API.
    """
    from core import doctor

    try:
        settings, trusted, has_content = doctor.load_settings_readonly(
            project_path
        )
    except (ValueError, OSError) as exc:
        print(f"\nConfiguration error: {exc}\n", file=sys.stderr)
        return 1

    provider, model = resolve_runtime_defaults(args, settings)
    effort = resolve_effort(args, settings)
    provider_origin = doctor.describe_provider_origin(args.provider, settings)
    model_origin = doctor.describe_model_origin(args.model, settings)
    effort_origin = doctor.describe_effort_origin(args.effort, settings)

    attended = attended_origin = None
    unattended = unattended_origin = None
    review = review_origin = None
    granted_tools: tuple[str, ...] = ()
    grant_picker_requested = False

    if args.mode == "research":
        sources = config_loader.settings_sources()
        unattended = resolve_unattended(args, settings)
        if args.attended:
            unattended_origin = "--attended flag"
        elif args.unattended:
            unattended_origin = "--unattended flag"
        elif settings.get("research", {}).get("unattended") is not None:
            tier = sources.get("research.unattended", "merged")
            unattended_origin = f"settings.json research.unattended ({tier})"
        else:
            unattended_origin = "research_unattended in config.yaml"

        attended = not unattended and resolve_attended(args, settings)
        if args.attended is not None:
            attended_origin = "--attended flag"
        elif settings.get("research", {}).get("approval_mode") == "attended":
            tier = sources.get("research.approval_mode", "merged")
            attended_origin = f"settings.json research.approval_mode ({tier})"
        elif attended:
            attended_origin = "research_approval_mode in config.yaml"
        else:
            attended_origin = "default"

        review = resolve_review(args, settings)
        if args.review is not None:
            review_origin = "--review flag" if args.review else "--no-review flag"
        elif settings.get("research", {}).get("subagent_review") is not None:
            tier = sources.get("research.subagent_review", "merged")
            review_origin = f"settings.json research.subagent_review ({tier})"
        else:
            review_origin = "research_review in config.yaml"

        if args.grant_tools is GRANT_PICKER:
            grant_picker_requested = True
        elif isinstance(args.grant_tools, str):
            granted_tools = tuple(
                part.strip() for part in args.grant_tools.split(",")
                if part.strip()
            )

    ctx = doctor.DoctorContext(
        surface="launch",
        mode=args.mode,
        provider=provider,
        provider_origin=provider_origin,
        model=model,
        model_origin=model_origin,
        effort=effort,
        effort_origin=effort_origin,
        project_path=os.path.realpath(project_path),
        project_trusted=trusted,
        has_project_content=has_content,
        attended=attended,
        attended_origin=attended_origin,
        unattended=unattended,
        unattended_origin=unattended_origin,
        review=review,
        review_origin=review_origin,
        scout=bool(args.scout),
        granted_tools=granted_tools,
        grant_picker_requested=grant_picker_requested,
        mcp_connected=False,
    )
    for line in doctor.report_lines(ctx):
        print(ansi.for_display(line))
    return 0


def _spells(item: str, flag: str) -> bool:
    """Whether *item* is `flag` as argparse reads it: whole, or cut to a
    beginning no other flag shares."""
    if item == flag:
        return True
    if not item.startswith("--") or not flag.startswith(item):
        return False
    known = [option for action in build_parser()._actions
             for option in action.option_strings]
    return item not in known and [
        option for option in known if option.startswith(item)] == [flag]


def _drop_flag(args: list, flag: str, takes_value: bool = True) -> list:
    """`args` without `flag` and its value, in either spelling.

    argparse accepts `--thread X` and `--thread=X` alike, so a relaunch
    that handled only the first would pass the old thread AND the new one,
    and argparse would keep the last -- which happens to be right, and
    would stop being right the day the order changed.
    """
    out, skip = [], False
    for item in args:
        if skip:
            skip = False
            continue
        name, equals, _ = str(item).partition("=")
        if _spells(name, flag):
            skip = takes_value and not equals
            continue
        out.append(item)
    return out


def relaunch_argv(request, argv=None) -> list:
    """The command line that relaunches this harness where it left off.

    THIS LAUNCH'S ARGUMENTS, with three replaced. Everything else is
    carried verbatim because the user typed it and a restart is not a
    chance to reinterpret it.

      * `--thread` becomes the conversation that was open, so the restart
        reopens where it was rather than starting an empty thread beside
        it. Replaced rather than appended, since this launch may have had
        one and `/new` or `/resume` may have moved on from it.
      * `--provider` / `--model` are named only when THIS launch pinned
        them, which is the fact `request` carries. Unpinned, the
        remembered pair in tui/preferences.py answers at the next launch
        exactly as it did at this one, and writing a flag the user never
        typed would outrank it.
      * `--ssh-target` is named only while this launch's pick still holds
        (ROADMAP_v3 §149, ST37, ST39): under its current name after a
        rename, and not at all once `/ssh use` replaced it -- the newer
        choice, remembered -- or it was deleted.

    And three DROPPED, each because the first launch already did what it
    asks. `--preset` was written into config.yaml, and the file is what
    this restart is for: carried, it would write the preset again over the
    change the person just made. `--trust-project` granted what the project
    held then, and an unchanged project is still trusted: carried, it would
    grant whatever the project holds by now without showing it. And
    (ROADMAP_v3 §101) `--ref`. A reference is thread
    state, attached at the first launch to the thread that launch opened,
    so the thread the restart reopens already holds it; carried, it would
    summarise every source again -- a model call apiece the user did not
    ask for -- and, after a `/new`, attach the first launch's references to
    a conversation that never had them.

    Pure, and separate from the exec for that reason: what a relaunch
    should consist of is worth asserting without replacing the test
    process to find out.
    """
    import ssh_targets

    argv = list(sys.argv if argv is None else argv)
    rest = argv[1:]
    for flag in ("--thread", "--provider", "--model", "--ref",
                 "--ssh-target", "--preset"):
        rest = _drop_flag(rest, flag)
    rest = _drop_flag(rest, "--trust-project", takes_value=False)
    # §178. The setup is what asked for this relaunch.
    rest = _drop_flag(rest, "--setup", takes_value=False)
    picked = ssh_targets.launch_pick()
    if picked is not None:
        rest += ["--ssh-target", picked]
    if request.thread_id:
        rest += ["--thread", request.thread_id]
    if request.provider:
        rest += ["--provider", request.provider]
    if request.model:
        rest += ["--model", request.model]
    return [sys.executable, argv[0], *rest]


def replace_process(command: list) -> int:
    """Become `command`. Returns only on Windows, and only when it exits.

    POSIX REPLACES THE PROCESS. `execv` keeps the pid, the terminal and
    the parent's wait, so `bin/venastine.mjs` -- which runs this under
    `spawnSync` with inherited stdio -- is none the wiser.

    WINDOWS HAS NO EXEC. The C runtime emulates `execv` by starting a new
    process and exiting, which gives the replacement a DIFFERENT pid: the
    launcher's wait on this one would return, and the shell prompt would
    come back over a terminal the replacement is still drawing in. So this
    process stays, as a waiter around the new one, and passes its exit
    code up. One extra idle process per restart is the price, and it is
    the only arrangement that keeps the terminal single-owner.

    The teardown has already run by the time this is called -- see the
    call site -- so nothing is held open across it either way.

    BATCH 121 NAMES WHAT "SINGLE-OWNER" COSTS ON THIS PATH. The waiter
    keeps THIS process alive with the console inherited, so anything of
    ours still reading stdin reads the replacement's keystrokes. The
    handover before run_tui() is what makes that safe -- it is the same
    defect as the trust prompt's, one process boundary further along, and
    it is covered by the same release rather than by a second guard.
    """
    if os.name == "nt":
        import subprocess
        return subprocess.call(command)
    os.execv(command[0], command)
    raise AssertionError("execv returned")  # pragma: no cover


#: What `--setup` can be given with. It is a TUI launch and nothing else.
_WITH_SETUP = frozenset({"setup", "tui", "trust_project"})


def _alone(parser, args, flag: str, allowed) -> None:
    """Refuse *flag* beside anything that is not in *allowed*."""
    for action in parser._actions:
        if (action.dest not in allowed and action.dest not in ("help", "version")
                and getattr(args, action.dest, None)
                != parser.get_default(action.dest)):
            name = (action.option_strings or ["a query"])[0]
            parser.error(f"{flag} runs by itself and does not take {name}.")


def _has_terminal() -> bool:
    """Whether somebody can see a screen here and answer it."""
    try:
        return _stdin_is_terminal() and sys.stdout.isatty()
    except (AttributeError, ValueError):        # closed, or replaced
        return False


def _check_setup_args(parser, args) -> None:
    """`--setup` is `--tui` with the installer open over it (ROADMAP_v4 §178,
    GI2), so it needs what a TUI needs."""
    if not args.setup:
        return
    from security import hosted

    _alone(parser, args, "--setup", _WITH_SETUP)
    if hosted.is_shared():
        parser.error("--setup is off in a shared demo.")
    if not _has_terminal():
        parser.error("--setup needs a terminal. For a script, --set "
                     "name=value writes a setting and --preset picks a "
                     "preset.")
    args.tui = True


def run_set_command(pairs: list) -> int:
    """`--set name=value`, all of them or none (ROADMAP_v4 §178, GI19).

    The typed form, the checks and the write are `/config`'s. A setting that
    `/config` confirms is refused: nobody is here to be asked, and a script
    that turns one on should say so with `--preset`, whose name says what it
    is.
    """
    from security import hosted

    def refuse(words: str) -> int:
        print(f"[error] {ansi.for_display(words)} Nothing was written.",
              file=sys.stderr)
        return 2

    if hosted.is_shared():
        return refuse("--set is off in a shared demo: config.yaml is one file "
                      "that every visitor's session reads.")
    try:
        draft = config_edit.Draft()
        for pair in pairs:
            name, equals, typed = pair.partition("=")
            name = name.strip()
            if not equals or not name:
                return refuse(f"--set takes name=value, not {pair!r}.")
            with draft.reading():
                row = config_edit.find(name)
            if row is None:
                return refuse(config_edit.no_such_key(name))
            if config_edit.authority_key(row.name):
                return refuse(f"{row.name} decides what the harness may do, "
                              f"so --set does not write it. Change it in "
                              f"/config, which asks first, or pick a --preset.")
            draft.set(row.name, config_edit.parse_value(row, typed))
        changes = draft.differences()
        wrote = draft.write()
    except config_edit.ConfigChanged:
        return refuse("config.yaml changed while this was being worked out.")
    except (ValueError, OSError) as exc:
        return refuse(f"--set: {exc}")
    if not wrote:
        print("config.yaml holds that already.")
    for name, before, after in changes:
        print(ansi.for_display(
            f"{name}: {config_edit.shown(before)} -> "
            f"{config_edit.shown(after)}"))
    return 0


def _check_mode_args(parser, args) -> None:
    """Refuse the argument combinations that name no launch, for a launch
    that starts a chat or a research run.

    ABOVE EVERYTHING THAT WRITES. These sat below the trust prompt, the
    database and `--preset`'s write, so a refused command line had already
    changed something. They read the arguments and nothing else, so nothing
    is lost by asking first.

    A command that runs and exits -- the memory, secrets, SSH, summary, init
    and run-store ones -- returns before a mode is read and was never
    checked here, and is not now: this refuses what it always refused.
    """
    if (args.compare_runs or args.research_settings
            or args.sweep_constants is not None or args.model_table
            or (args.study and args.study[0] not in ("run", "judge"))
            or args.memories or args.forget or args.secrets or args.ssh
            or args.summary is not None):
        return
    # ROADMAP_v3 §98. --resume names a research run, so it implies the mode
    # rather than requiring it to be typed too. Ahead of the check below
    # that wants a query for --mode research, because a resumed run keeps
    # its own query and must not be given another.
    if args.resume is not None:
        if args.tui:
            parser.error("--tui does not take --resume; use /research "
                         "--resume inside the TUI.")
        if args.query:
            parser.error("--resume takes no query: a resumed run keeps the "
                         "query it was started with.")
        args.mode = "research"
        if args.resume is RESUME_LIST:
            return
    if args.init or args.project_config:
        return
    if args.tui and args.mode == "research":
        # §16 ships the chat shell; research mode's coarse progress view
        # is driven from inside the TUI, not from a launch flag.
        parser.error("--tui does not take --mode research; use /research inside the TUI.")
    if args.mode == "research" and not args.query and args.resume is None:
        parser.error("--mode research requires a positional query argument "
                     "(or --resume, to pick up a run that stopped).")
    if args.tui and args.query:
        # The parser help says a positional query is "sent as the first
        # message", and tui.app.run() has no first-message parameter --
        # so this combination silently dropped it. Refusing is honest;
        # adding a first-message path to the TUI is §16 scope.
        parser.error(
            "--tui does not take a positional query; start the TUI and "
            "type your message, or drop --tui to send it directly.")
    if args.usage_json is not None:
        if args.tui:
            parser.error("--tui does not take --usage-json; /usage shows "
                         "the counts inside the TUI.")
        if args.mode == "research" or args.study:
            parser.error("--usage-json applies to chat mode; a research "
                         "run keeps its own token totals in its record.")
        from core import usage_export
        problem = usage_export.check_path(args.usage_json)
        if problem:
            parser.error(problem)
    if args.attended and args.unattended:
        parser.error("--attended asks about every gated call and "
                     "--unattended asks nothing; choose one.")
    if args.scout and args.resume is not None:
        parser.error("--scout starts a new run; a resumed run goes on in "
                     "the mode it was started in.")
    if (args.grant_tools is not None or args.attended is not None
            or args.review is not None or args.unattended is not None
            or args.scout) and args.mode != "research":
        # Chat is interactive by definition, so a pre-flight grant there
        # would be authorising up front what is about to be asked anyway --
        # and silently widening chat is not what a flag documented for
        # research should do. --tui lands here too (its mode is chat),
        # which is why the message names the in-TUI spelling.
        #
        # §29 (N8), audit #141: --review and --no-review are documented
        # the same way -- --help renders both as "Research mode: ..." --
        # and were not in this condition, so resolve_review() computed a
        # value that run_chat has no parameter for and nothing was said.
        # `is not None` covers both spellings: --no-review in chat is
        # equally meaningless, and refusing one while tolerating the
        # other makes the guard a special case instead of a rule.
        parser.error(
            "--grant/--grant-tools/--attended/--review apply to "
            "--mode research. Inside the TUI, use "
            "/research --grant --attended --review <query>.")


def main(argv=None) -> int:
    """The CLI, as a function (ROADMAP_v2 §29, N7). Returns an exit code.

    Audit #102: everything below used to sit under `if __name__ ==
    "__main__":`, so nothing in the startup sequence was importable --
    not the four parser.error() validations, each carrying a comment
    about a real bug it fixed; not the ordering of the early-exit
    commands; not the `finally: teardown_mcp`, which is `finally` rather
    than "at the end" for a reason worth a test. build_parser's docstring
    already claimed it was "separated from main() so tests can exercise
    argument parsing without side effects", naming a function that did
    not exist.

    SystemExit still propagates rather than being converted: parser.error
    raises it with code 2, and run_research with code 1 on a failed
    pipeline. This returns a code only where it decides one.
    """
    # ROADMAP_v3 §79 (HD6). FIRST, before anything reads a credential: a
    # hosted session marks itself non-dumpable, so another visitor's process
    # in the same container cannot read its memory or environment. Here and
    # not in the bridge, because an exec resets the flag. And it ends with
    # the bridge (HD8) rather than outliving it as an orphan.
    from security import hosted

    if hosted.is_hosted():
        hosted.make_undumpable()
        hosted.die_with_parent()

    parser = build_parser()
    args = parser.parse_args(argv)
    _refuse_a_data_command_under_tui(parser, args)
    if args.set_values:
        _alone(parser, args, "--set", {"set_values"})
        return run_set_command(args.set_values)
    _check_setup_args(parser, args)
    _check_ssh_args(parser, args)
    if args.same_config and not args.compare_runs:
        parser.error("--same-config requires --compare-runs.")
    if args.allow_embedding and not args.compare_runs:
        parser.error("--allow-embedding requires --compare-runs.")
    if args.min_similarity is not None and not args.compare_runs:
        parser.error("--min-similarity requires --compare-runs.")
    _check_study_args(parser, args)
    _check_doctor_args(parser, args)
    if (args.compare_runs or args.research_settings
            or args.sweep_constants is not None or args.model_table) and (
        args.query or args.resume is not None or args.mode == "research"
        or args.memories or args.forget or args.secrets or args.ssh
        or args.summary is not None
        or args.init or args.project_config or args.scout
    ):
        parser.error("Research run inspection takes stored run IDs and runs by itself.")
    if not args.doctor:
        _check_mode_args(parser, args)
        # Below parse_args for #101's other half: this creates the log
        # DIRECTORY, so --help left one behind too. Nothing above logs
        # anything -- argparse reports its own errors on stderr and exits.
        # ROADMAP_v3 §109 (LC5): `--doctor` writes nothing to disk, log directory
        # included.
        configure_logging()

    # A workspace overlapping the harness's own tree -- or the user-tier
    # state that decides what it trusts and what it spawns -- is refused
    # here AND inside the sandbox. security/sandbox.py is the boundary,
    # because it is the one thing no tool can route around; this is the
    # legibility half. Finding out that AGENT_WORKSPACE is misconfigured
    # through a failed tool call in the middle of a task is a bad way to
    # learn it, so it is a launch failure as well.
    #
    # Below configure_logging so the reason can be logged, and above
    # create_db_and_tables so a refused launch does not leave a database
    # behind -- the same argument audit #101 makes one line down.
    # §40 (UN2). ABOVE check_workspace, and that ordering is not
    # cosmetic: the posture is what a later batch lets decide whether the
    # workspace guard runs at all. Below parse_args because the command
    # line feeds it; below configure_logging so the warnings below have
    # somewhere to go.
    #
    # ROADMAP_v3 §141 (CP9). `--preset` is the first flag that feeds the
    # posture: it is worked out HERE, above every posture reader, and its
    # fields fold in through `apply_cli`. It is written into config.yaml
    # further down, below the last refusal that reads the posture. So
    # on a --preset launch that changes anything, the guard is LIVE: a
    # reader that ran above this call raises rather than acting on the
    # values from before the preset. Without the flag this passes nothing,
    # the guard has no change to detect, and the source scan in
    # `test_posture.py` (IMPORT time) is the only pin. Keep this call here,
    # and keep it FIRST among posture readers.
    preset, preset_fields = None, {}
    if args.preset:
        try:
            preset, preset_fields = _stage_preset(args.preset)
        except (OSError, ValueError) as exc:
            return _preset_not_written(args.preset, exc)
    posture.apply_cli(**preset_fields)
    if not args.doctor:
        _announce_posture()

    # ROADMAP_v3 §149 (ST10, ST38). `--ssh-target` picks where SSH commands
    # go for this launch, without writing the targets file. Refused while the
    # backend is off, as config.yaml leaves it -- a flag that does nothing
    # is LF5's defect -- and here, below the posture, which is what says.
    if args.ssh_target is not None:
        import ssh_targets

        if not posture.current().allow_ssh_backend:
            print(f"[error] --ssh-target {args.ssh_target} picks where SSH "
                  f"commands go, and the SSH backend is off: turn "
                  f"ssh_commands on in config.yaml or /config first. "
                  f"Nothing was started.", file=sys.stderr)
            return 2
        try:
            ssh_targets.pick_for_launch(args.ssh_target)
        except ssh_targets.TargetsError as exc:
            print(f"[error] --ssh-target {args.ssh_target}: {exc}. Nothing "
                  f"was started.", file=sys.stderr)
            return 2

    workspace_refusal = protected_paths.check_workspace(config.WORKSPACE_DIR)
    if workspace_refusal:
        logger.error("%s", workspace_refusal)
        print(f"[error] {workspace_refusal}", file=sys.stderr)
        return 2

    # THE PROJECT IS THE WORKSPACE WHEN ONE WAS NAMED (batch 44, reversing
    # RM6). Everything downstream follows from this one line, because
    # config_loader.get_project_path() is the single resolver: /init's
    # destination (project_init.generator and, decisively,
    # write_project_doc's own _project_root), D17 workspace trust, the
    # `.venastine/` config tier, and UserMemory's project scope (D25/M12).
    #
    # RM6 said the opposite -- trust keys off cwd, AGENT_WORKSPACE is a
    # permission boundary and "deliberately not a project path" -- and the
    # report that reopened it is what that split actually looks like in
    # use: with AGENT_WORKSPACE set, read/write/edit/shell were correctly
    # confined to the project while /init scaffolded documentation into
    # the HARNESS. One session, two different ideas of where the work was.
    #
    # MOVED UP HERE IN BATCH 107, from below create_db_and_tables, so the
    # refusal underneath it can sit where it has to. Nothing between the
    # two positions read it; it depends only on config and the cwd.
    #
    # UNCHANGED IN BATCH 111, and deliberately: WORKSPACE_DIR_EXPLICIT now
    # answers to `workspace_is_project` as well as to AGENT_WORKSPACE
    # (TECHNICAL_DEBT 28), and the whole point of putting the OR inside
    # config_schema.derived_values is that this line never learns there are
    # two routes. One question, asked once, answered in the config layer.
    project_path = (os.path.realpath(config.WORKSPACE_DIR)
                    if config.WORKSPACE_DIR_EXPLICIT else os.getcwd())

    # TECHNICAL_DEBT 26. The other half of the guard six lines up, and it
    # exists because that one only ever saw a workspace someone NAMED.
    # With nothing naming one the line above falls back to os.getcwd(),
    # so launching from the install tree made the harness its own project
    # -- the same state check_workspace refuses, reached by saying nothing.
    # Measured from an owner report (batch 96) and reproduced before the
    # fix (batch 107): the trust prompt listed the harness's own AGENTS.md.
    #
    # THIS POSITION IS AS MUCH THE FIX AS THE COMPARISON IS. Above
    # create_db_and_tables, so a refused launch leaves no database behind
    # -- audit #101's argument for moving that call, and it applies to the
    # second refusal exactly as it did to the first. And above
    # load_project_config, because the reported SYMPTOM is produced inside
    # it, by _ensure_workspace_trust: a refusal printed after that prompt
    # would be a refusal after the damage.
    #
    # Above the early-exit commands too, so --memories, --forget,
    # --summary, --init and --secrets are all refused. One rule with no
    # exceptions (owner decision, batch 107). Four of the five are
    # project-scoped and refusing them is the point -- --memories here
    # would list the HARNESS's memories. --secrets is the one that is not,
    # and it is refused anyway, because a guard with one exception is a
    # guard someone has to remember.
    project_refusal = protected_paths.check_project(project_path)
    if project_refusal:
        logger.error("%s", project_refusal)
        print(f"[error] {project_refusal}", file=sys.stderr)
        return 2

    # The preset's write (CP3, CP9), once nothing above can refuse the
    # launch, and before anything below is started or created.
    if preset is not None and preset.lines:
        try:
            config_edit.commit(preset)
        except (OSError, ValueError, config_edit.ConfigChanged) as exc:
            return _preset_not_written(args.preset, exc)

    # ROADMAP_v3 §109 (LC1, LC5): read-only launch preview. Runs below
    # check_workspace/check_project (batch 107's no-exceptions rule) and above
    # create_db_and_tables, load_project_config's trust prompt,
    # credentials.prepare_store and setup_mcp so it writes nothing and prompts
    # for nothing.
    if args.doctor:
        return run_doctor_command(args, project_path)

    # §29 (N6), audit #101. BELOW parse_args, which is where --help and a
    # typo'd flag exit -- both of which used to create a 77 KB six-table
    # SQLite database and a log directory in whatever directory they were
    # run from, for output that touches no data at all. The file already
    # made exactly this argument one level down, about MCP: "argument
    # validation before connecting anything: parser.error() exits, and
    # doing it after setup_mcp() would spawn stdio server subprocesses
    # only to abandon them on the way out."
    #
    # Everything that SURVIVES parse_args does need the schema, contrary
    # to #101's own text: --memories reads usermemory, --summary reads
    # threadsummary, and --init runs a real model turn through
    # RunAgentLoop.run_agent_conversation, which logs messages. So one
    # relocation covers it, rather than an _ensure_storage() that a new
    # path can forget to call.
    create_db_and_tables()

    # SAFE BY TWO ORDERINGS, ONE OF WHICH ALREADY EXISTED: check_workspace()
    # refuses a workspace that is, or sits inside, the harness install
    # tree, and since batch 107 check_project() refuses the implicit route
    # to the same place. So the project can never become the harness --
    # and both guards are load-bearing for a second reason, which is why
    # the launcher must still never set the variable.
    settings = load_project_config(project_path, args.trust_project)
    if (args.compare_runs or args.research_settings
            or args.sweep_constants is not None or args.model_table):
        from core.reasoning import run_variance

        try:
            if args.research_settings:
                report = run_variance.settings_report(args.research_settings)
            elif args.model_table:
                # ROADMAP_v3 §116 (QA2). The run store only, as the sweep.
                from core.reasoning import model_table

                report = model_table.table()
            elif args.sweep_constants is not None:
                # ROADMAP_v3 §115 (ME2). No model, no embedder: nothing to
                # open or ask, so the provider store stays shut.
                from core.reasoning import constant_sweep

                report = constant_sweep.sweep(args.sweep_constants)
            else:
                import credentials

                credentials.prepare_store(ask=_store_passphrase_ask())
                similarity = (run_variance.MIN_COSINE if args.min_similarity is None
                              else args.min_similarity)
                def confirm_embedding(body):
                    if args.allow_embedding:
                        return True
                    return _ask(f"{ansi.for_display(body)} [y/N] ").strip().lower() in ("y", "yes")

                confirm = (confirm_embedding
                           if args.allow_embedding or _stdin_is_terminal() else None)
                report = run_variance.compare(args.compare_runs, same_config=args.same_config,
                                              min_similarity=similarity,
                                              confirm_embedding=confirm)
        except run_variance.ComparisonError as exc:
            print(ansi.for_display(run_variance.redact_claim_data(str(exc))), file=sys.stderr)
            return 1
        print("\n".join(ansi.for_display(line) for line in report.splitlines()))
        return 0
    if args.study and args.study[0] not in ("run", "judge"):
        # ROADMAP_v3 §115 (ME3). The study's record and the run store only:
        # nothing is sent, so the provider store stays shut.
        return run_study_data(args.study, held_out=args.held_out,
                              sample=args.sample)
    provider, model = resolve_runtime_defaults(args, settings)
    effort = resolve_effort(args, settings)

    # #138. Say at launch what /model says on a switch -- the file, the
    # provider, the key -- because both shells otherwise print
    # "Provider: ANTHROPIC" and discover at the FIRST MODEL CALL that no
    # providers.json exists, in a message that names neither the file nor
    # the key. Warn-only, per /model's own split: a local endpoint takes
    # no key, so refusing would block a real configuration. Skipped for
    # the two pure-data commands that run no model call; kept for
    # --summary and --init, which do.
    #
    # Batch 44: the TUI path no longer computes these here. `provider` is
    # resolve_runtime_defaults' answer, and §43's remembered /model pair is
    # restored later, inside VenastineApp.__init__ -- so a list frozen at
    # this line named the CONFIG provider while the banner one row above it
    # named the restored one. The app computes its own against the pair it
    # will actually call. Fixed at the producer: the check was right and
    # its input was wrong.
    #
    # ROADMAP_v3 §124 (KS4, KS5). The provider store opens FIRST, so the
    # warnings below read keys it holds -- and before either shell, because
    # a passphrase is asked on the terminal, which the TUI is about to take.
    # Not for the data commands, which call no model and must not prompt.
    # What it has to say rides on startup_notices with the mcp line.
    store_lines = []
    no_model_call = (
        args.memories or args.forget or args.secrets or args.ssh
        # `--summary` runs before either of these is reached, and it calls a
        # model, so beside one it still needs the store.
        or (args.summary is None
            and (args.resume is RESUME_LIST
                 or (args.project_config
                     and not (args.init and (args.software_project
                                             or args.research_project))))))
    if not no_model_call:
        import credentials
        store_lines = credentials.prepare_store(ask=_store_passphrase_ask())
        if not args.tui:
            for warning in credentials.provider_startup_issues(provider):
                print(f"[warning] {ansi.for_display(warning)}")
            if args.summary is None and not args.init:
                # ROADMAP_v4 §178. A chat or a research run on the plain CLI.
                from core import setup as _setup

                line = _setup.plain_launch_line()
                if line:
                    print(f"[warning] {line}")

    # §21b M15. AFTER load_project_config, because scoping needs the
    # resolved project path -- and before any MCP setup, since neither
    # command runs a model or needs a tool.
    if args.memories or args.forget:
        return run_memory_command(args)

    # ROADMAP_v3 §49 slice 5a. Beside the memory commands: no model call,
    # no MCP server, no thread. ABOVE them in importance only in that it
    # must run before anything could need a secret, which nothing here
    # does -- so the ordering is alphabetical rather than load-bearing.
    if args.secrets:
        return run_secrets_command(args)

    # ROADMAP_v3 §149 (ST10). Beside --secrets, for its reasons.
    if args.ssh:
        return run_ssh_command(args)

    # §21c (M21). Beside the memory commands and for the same reasons: it
    # needs the resolved project path for nothing, but it DOES need the
    # resolved provider/model, and it runs no tool and needs no MCP server.
    if args.summary is not None:
        return run_summary_command(args, provider, model)

    # ROADMAP_v3 §98. The two arguments --resume refuses are refused with
    # the rest, in `_check_mode_args`.
    if args.resume is RESUME_LIST:
        return run_resume_list()

    # §24. Beside the others, and AFTER load_project_config for a reason the
    # rest do not share: the generator resolves its destination through
    # config_loader.get_project_path(), and reads the trust state that
    # initialize() has just settled.
    if args.init:
        return run_init_command(args, provider, model)
    if args.project_config:
        # REFUSED rather than ignored, unlike its two siblings above.
        # Someone who types this and gets an ordinary chat session has
        # been told nothing about why their project has no settings.json.
        # The older two keep their silence: changing them is a behaviour
        # change, and this one has no users yet to surprise.
        print("--project-config is part of --init. "
              "Re-run as: --init --project-config")
        return 1

    # §29 (N6). BELOW the early-exit commands, because this exists to keep
    # the THREAD PICKER uncluttered and none of them shows one -- while
    # #82 measured the sweep at 441ms on a 2000x2000 database, per launch.
    # Still AFTER create_db_and_tables, which is what ensures the column
    # it reads.
    _classify_legacy_threads()

    # Batch 121. Pre-mount facts a user has to be told, carried rather
    # than printed: on the TUI path a print here is erased by Textual the
    # moment it renders (#138), and the non-TUI branch below prints them
    # to a stdout nothing erases. The provider store's lines first: they
    # were made first, and one may say a key is not available.
    startup_notices = list(store_lines)

    # ROADMAP_v3 §141 (CP7) & §149 (ST8, ST9, ST14). Every launch names its
    # preset, imports retired `ssh_*` keys if needed, and names the active SSH
    # target while the backend is on. Not in a shared deployment, where nobody
    # can pass a flag or edit the image's config.yaml.
    if not hosted.is_shared():
        preset_line = presets.launch_line()
        logger.info("%s", preset_line)
        startup_notices.append(preset_line)
        startup_notices.extend(_moved_name_lines())
        startup_notices.extend(_import_retired_ssh_keys())
        ssh_line = _ssh_target_line()
        if ssh_line:
            logger.info("%s", ssh_line)
            startup_notices.append(ssh_line)

    # The user tier has TWO plausible homes -- the harness root and
    # ~/.config/venastine -- and nothing in a running session says which
    # is real, so an edit goes into a file the harness never reads. Owner
    # request: create the real one, empty, and name it. The skeleton is
    # §24's own render_mcp(), not a second copy of it.
    from mcp_client import config as mcp_config
    created = mcp_config.ensure_user_config()
    # §79 (batch 168): not in a shared deployment, where the file is in a
    # session directory deleted with the tab and no tool there can edit it
    # -- the notice only printed a temporary path at every visitor.
    if created and not hosted.is_shared():
        startup_notices.append(
            f'[mcp] created {created} -- your own MCP servers go in this '
            f'file, under "mcpServers". Project servers stay in '
            f'.venastine/mcp.json, where the trust prompt covers them.')
    # ROADMAP_v3 §123 (WD4). Once per user: the first launch whose
    # workspace is the launch folder says so, and that a subfolder made for
    # the agent is the narrower choice. On this channel for the mcp line's
    # reason -- a print here is erased by the TUI -- and recorded as shown
    # when it is put here, since both shells write every line they carry.
    from core import launch_notices
    workspace_notice = launch_notices.workspace_notice()
    if workspace_notice:
        startup_notices.append(f"[workspace] {workspace_notice}")

    mcp = setup_mcp(project_path)
    # ROADMAP_v4 §166, slice 2 (PN20). A plugin's tools, beside MCP's and for
    # the same reason as there: before any grant is asked for, so the tools
    # a research grant can cover are already named. Registering starts no
    # runner; each plugin's starts on its first call.
    from core import plugin_tools
    plugin_tools.setup(project_path)
    # Batch 84. Set only by a `/config` write the user chose to apply. The
    # relaunch happens AFTER the teardown below, never from inside the TUI:
    # the MCP servers are subprocesses of this one and the database is open,
    # and a process replaced from in there would never reach that `finally`.
    restart = None
    if not args.tui:
        for line in startup_notices:
            print(line)
        # The CLI shells print to a stdout nothing erases, so the launcher's
        # own print of the config merge report already reached the user on
        # this path. Marking it seen here stops a later TUI session replaying
        # a report they have read; the TUI branch below marks it at mount
        # instead, after writing it into the transcript where it survives.
        config_update.mark_report_seen()
    try:
        if args.tui:
            # Detach the stderr handler before Textual takes the screen.
            # Everything logged up to this point -- database creation, the
            # trust prompt, MCP server connections -- is pre-mount and
            # belongs on stderr, which is why this re-configures HERE
            # rather than at the top of main(): the flag isn't parsed yet
            # up there, and those messages genuinely want a terminal.
            #
            # From here on stderr would paint over the rendered UI, so the
            # rotating file keeps everything and tui/app.py routes
            # WARNING+ into the transcript. configure_logging is
            # documented idempotent and clears handlers first, so this is
            # a re-attach rather than a second stack.
            configure_logging(stderr=False)
            from tui.app import run as run_tui
            # #138. The warnings travel INTO the app rather than being
            # printed: anything on stdout before Textual takes the screen
            # vanishes the moment it renders, and TranscriptLogHandler is
            # attached only at mount -- so this pre-mount print would be
            # seen by nobody. on_mount writes each into the transcript.
            # §43 (RM3). Whether a FLAG named the pair, which the
            # resolved values above can no longer say -- and the TUI
            # needs it to know whether a remembered /model choice may
            # apply. Computed from args rather than by comparing the
            # resolved pair against settings.json, which would read a
            # flag that happens to match the configured value as absent.
            # BATCH 121, AND IT MUST BE THE LAST THING BEFORE THE APP.
            # Textual reads this console from its own thread
            # (win32.EventMonitor, or the selector on POSIX), so a reader
            # left parked here is a SECOND reader on one terminal and the
            # parked read wins: measured, an EventMonitor-shaped loop saw
            # 0 of 5 injected characters with the trust prompt's pump
            # alive and 5 of 5 without it. That is the owner's report --
            # a UI that animates and ignores the keyboard, Ctrl included,
            # because `enable_application_mode` clears
            # ENABLE_PROCESSED_INPUT and Ctrl+C is just another key event
            # in the queue the wrong reader is draining.
            #
            # Nothing should refuse -- the pre-TUI prompts, the trust
            # prompt and the provider store's passphrase (batch 316),
            # start no pump -- and the warning exists because the
            # alternative symptom is silence.
            if not _release_terminal():
                startup_notices.append(
                    "[warning] something else is still reading this "
                    "terminal, so keyboard input may be lost. Restart "
                    "the harness in a fresh terminal.")
            # ROADMAP_v3 §101. --effort, --thread and --ref reach the TUI
            # too: before it this call carried the pair and nothing else,
            # so all three were read, validated and dropped without a
            # word. `effort_pinned` is cli_pinned's shape, for its reason.
            # tests/test_cli.py's TestEveryFlagReachesTheTuiOrIsRefused is
            # the census that every flag is consumed here, refused above,
            # or modifies --init (LF3); a data command under --tui is
            # refused before anything runs (LF5).
            from core import doctor as _doctor
            from core import setup as _setup

            tui_effort = (settings.get("tui") or {}).get("effort")
            opens = (_setup.ASKED if args.setup
                     else _setup.opens_by_itself(_has_terminal()))
            restart = run_tui(
                provider, model, settings,
                cli_pinned=args.provider is not None or args.model is not None,
                startup_notices=startup_notices,
                effort=effort,
                effort_pinned=args.effort is not None,
                thread_id=args.thread,
                refs=args.ref,
                provider_origin=_doctor.describe_provider_origin(
                    args.provider, settings),
                model_origin=_doctor.describe_model_origin(
                    args.model, settings),
                effort_origin=_doctor.describe_effort_origin(
                    args.effort, settings, tui_effort=tui_effort),
                **({"setup": opens} if opens else {}),
            )
        elif args.study:
            # ROADMAP_v3 §115 (ME3). After setup_mcp for the reason below,
            # though a study cell grants nothing and so reaches no gated tool,
            # and a judge has no tools at all (ME19).
            if args.study[0] == "judge":
                return run_study_judge(args.study[1], held_out=args.held_out)
            return run_study(args.study[1], provider, model,
                             ensemble_mode=settings.get("ensemble_mode"),
                             ensemble_n=settings.get("ensemble_n"),
                             effort=effort)
        elif args.mode == "research":
            # AFTER setup_mcp: the tools a grant can cover are named at
            # connection time, so asking any earlier would offer a list
            # that is empty for exactly the servers this exists to reach.
            review_on = resolve_review(args, settings)
            unattended = resolve_unattended(args, settings)
            run_research(
                args.query, provider, model,
                ensemble_mode=settings.get("ensemble_mode"),
                ensemble_n=settings.get("ensemble_n"),
                authorization=build_research_authorization(
                    args.grant_tools,
                    not unattended and resolve_attended(args, settings)),
                # Two facts, deliberately: whether the review runs, and
                # whether anyone can be asked about it. build_review_consent
                # returns None on a non-tty stdin, so a piped run still
                # gets the findings and still changes nothing (V6).
                subagent_review=review_on,
                review=(build_review_consent()
                        if review_on and not unattended else None),
                effort=effort,
                resume=args.resume,
                # ROADMAP_v3 §113 (WT5).
                ask=None if unattended else build_sources_channel(),
                unattended=unattended,
                scout=args.scout,
            )
        else:
            thread_id = args.thread
            if args.ref:
                # §21c (M21). A reference needs a thread to attach TO, and the
                # CLI otherwise creates one lazily on the first turn -- so with
                # --ref the thread is created here and printed, which is also
                # what makes it resumable. The cost of --ref with no message is
                # one empty thread, the same cost /new already carries.
                if thread_id is None:
                    from core.memory import ConversationMemory
                    thread_id = ConversationMemory().thread_id
                    print(f"[thread: {thread_id}]")
                attach_cli_refs(thread_id, args.ref, provider, model)
            from core import doctor as _doctor

            usage_sink = None
            if args.usage_json is not None:
                from core.usage_export import UsageSink
                usage_sink = UsageSink(args.usage_json)
            try:
                run_chat(
                    thread_id, provider, model, first_message=args.query,
                    effort=effort,
                    provider_origin=_doctor.describe_provider_origin(
                        args.provider, settings),
                    model_origin=_doctor.describe_model_origin(
                        args.model, settings),
                    effort_origin=_doctor.describe_effort_origin(
                        args.effort, settings),
                    usage_sink=usage_sink,
                )
            finally:
                if usage_sink is not None:
                    usage_sink.write()
    finally:
        # finally, not "at the end": run_research raises SystemExit(1) on a
        # failed pipeline, and Ctrl+C reaches here as KeyboardInterrupt.
        # Both are ordinary exits that must still reap child processes.
        #
        # ROADMAP_v3 §49 (SS6). Sessions first: killing them writes a row
        # into each owning thread saying what became of them, and that
        # write needs the database this process has not closed yet.
        _close_sessions()
        from tools.registry import registry
        teardown_mcp(mcp, registry)
        # The plugins' runners (§166 PN24). Their containers carry this
        # process's label, so _close_sessions' sweep above has already
        # ended them; this reaps the processes and removes their temporary
        # folders.
        try:
            plugin_tools.teardown()
        except Exception:          # noqa: BLE001 -- on the way out
            logger.exception("Could not stop the plugins' runners")
    if isinstance(restart, config_edit.RestartRequest):
        # Everything this process held is closed. `replace_process` does
        # not return on POSIX.
        print(f"[restarting to apply {restart.key}]")
        return replace_process(relaunch_argv(restart))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        # THE WINDOWS RESTART WAITER NEEDS THIS. `replace_process` keeps this
        # process alive around `subprocess.call` because Windows has no exec,
        # and the console delivers CTRL_C_EVENT to every process attached to
        # it -- so a Ctrl+C aimed at the RELAUNCHED TUI also lands here, and
        # an unhandled one prints a traceback over the child's live screen.
        # `bin/venastine.mjs` ignores SIGINT for the same reason, in its own
        # words: let the child own the terminal's interrupt.
        raise SystemExit(130) from None
