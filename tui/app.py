"""
tui/app.py

ROADMAP_v2 §16. The Textual app: streaming render, permission round-trip,
thread switching, slash commands, and the two ravens.

The shell hosts capabilities; it does not own them. D12 makes the CLI a
permanent fallback, so anything implemented here would be invisible to both
the CLI and the research pipeline -- which is why the question tool, todo
list, goal mode, and the rest land in their own sections (§18/§21/§22/§23)
and register into this shell rather than being written into it.

Two hard acceptance criteria live in this file:

  §16 AC2  a permission prompt shown mid-loop resumes the SAME generator with
       the user's answer. The worker thread blocks inside _run(), in this
       app's `ask` on the response channel (§23); the UI thread shows the
       modal and puts the decision on a queue that `ask` is waiting on.
       Nothing re-enters or restarts the generator. Before §23 the chat
       path did this differently from the research path -- the modal was
       pushed from on_loop_event and the loop itself held the queue --
       which was two mechanisms for one exchange.

  §16 AC3  a tool call that raises must not kill the app. Textual's run_worker
       defaults to exit_on_error=True, which would tear the whole TUI down
       on a transient network error, so exit_on_error=False plus an
       on_worker_state_changed handler are both required -- verified
       against textual 1.0.0's actual signature, not assumed.
"""

import functools
import json
import logging
import os
import queue
import re
import threading
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from time import monotonic, time
from uuid import UUID, uuid4

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.content import Content
from textual.css.query import NoMatches
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import ContentSwitcher, Footer, Header
from textual.worker import Worker, WorkerState

import config
import config_edit
import config_schema
import config_update
import ssh_targets
import storage
from agents import tui_commands as agent_commands
from agents.tui_commands import register_agent_commands
from core import (
    compaction,
    config_loader,
    live_runs,
    presets,
    session_wake,
    shell_sessions,
    usage_view,
)
from core import connect as model_connect
from core.agent_activity import AgentActivity
from core.approval import RunAuthorization
from core.call_view import call_entries
from core.cancel import CancelToken
from core.client import (
    ChatGPTUsageLimit,
    api_initialization,
    effort_choice,
    effort_levels_for_model,
)
from core.commands import TUI, absent_reason, parse_slash_command
from core.file_mentions import FileIndex, active_mention
from core.loop import (
    DEFAULT_PROVIDER,
    DEFAULT_SYSTEM_PROMPT,
    EMPTY_REPLY_END,
    HARNESS_EMPTY_REPLY,
    HARNESS_REASONING_ONLY,
    RunAgentLoop,
    advertisement_facts,
    agent_turn,
    session_tiers,
    stop_note,
    with_persona,
)
from core.memory import ConversationMemory

# Module scope, not inside _cmd_research: _split_research_flags needs the
# sentinel too, and two shells comparing against two different object()
# instances would look identical and behave differently.
from core.provider_errors import describe
from core.reasoning.authorization import GRANT_PICKER, NOTHING_TO_GRANT
from core.replay import EMPTY_REPLY_LINE, replay_entries
from core.session_view import live_entries, stored_entries
from memories.tui_commands import attach_launch_refs, register_memory_commands
from project_init.tui_commands import register_init_commands
from prompts import system_prompts
from safety.policy_enforcement import (
    check_output_policy,
    redact_diagnostic_text,
    redact_output_text,
)
from security import hosted, posture
from skills.tui_commands import register_skill_commands
from tools.base import OPENS_SESSION, OPENS_THREAD
from tools.builtin import file_ops
from tools.registry import registry as tool_registry
from tui import diffs, history, hosted_driver, meters, preferences, ravens, themes
from tui.commands import SlashCommand, bind
from tui.commands import registry as commands
from tui.screens import (
    NEW_ACCOUNT,
    NEW_PROVIDER,
    NEW_SSH_TARGET,
    PROVIDER_FLAGS,
    AccountPickerScreen,
    AgentPickerScreen,
    ClaimsScreen,
    ConfirmScreen,
    GrantPickerScreen,
    NoticeScreen,
    PermissionScreen,
    ProjectKindScreen,
    ProviderFormScreen,
    ProviderPickerScreen,
    QuestionScreen,
    ResumeRunPickerScreen,
    ReviewScreen,
    SecretScreen,
    SessionKillScreen,
    SourcesScreen,
    SshFormScreen,
    SshPickerScreen,
    SubagentSignoffScreen,
    ThreadPickerScreen,
    UsageRunPickerScreen,
)
from tui.settings_screens import (
    Marks,
    SettingEditor,
    SettingsScreen,
    SettingsSource,
    settings_screen,
)
from tui.widgets import (
    ANIMATION_INTERVAL,
    CONVERSATION_ROLES,
    SPINNER_INTERVAL,
    THREAD_VIEW_POLL_S,
    AgentPanel,
    AgentRow,
    CallSelected,
    EffortRaven,
    GoalBanner,
    NetworkLine,
    PostureBadge,
    PresetBadge,
    PromptInput,
    RavenPanel,
    ResearchProgress,
    SessionPanel,
    SessionSelected,
    SlashSuggest,
    SshTargetLine,
    ThinkingIndicator,
    ThreadCrumb,
    ThreadSelected,
    TodoPanel,
    Transcript,
    UsageLine,
    lineage_rows,
)

logger = logging.getLogger(__name__)


class FileMentionsReady(Message):
    """The background path snapshot has been replaced (§54)."""


#: The two tools whose call the transcript shows as a diff (§41, X4).
#: `read` is deliberately absent: it changes nothing, so there is no diff
#: to draw, and its one-line `▸ read  path` already says what happened.
DIFFED_TOOLS = ("write", "edit")

#: ROADMAP_v3 §49 (SS14). Which of the two session views `_viewing` is
#: holding. A live one is read from the manager and re-read on a timer;
#: a stored one is rebuilt once from the archive and never changes
#: again, so the tag is what keeps the poll off it.
_VIEW_LIVE = "live"
_VIEW_STORED = "stored"

#: ROADMAP_v3 §55 (TR10/TR11). The third tag `_viewing` can carry: one
#: tool call, rebuilt from the archive and never re-read. It joins the
#: tagged tuples rather than becoming a second flag beside `_viewing`,
#: for the reason that attribute's own comment gives -- two facts about
#: which pane is open can be true at once, and one of them gets stale.
#: `_viewing_live_session` already answers None for it, which is what
#: keeps the poll off a view that has nothing to re-read (TR11).
_VIEW_CALL = "call"

#: How much of a file the TUI will hold in order to diff it. NOT
#: `config.MAX_FILE_SIZE_BYTES`, which is 25 MB -- that is the bound on
#: what a tool may operate on, and this is the bound on what a transcript
#: block is worth. Past it the diff degrades rather than disappearing:
#: `write` renders as an all-new block, `edit` as its own old/new text
#: without line numbers.
DIFF_SNAPSHOT_MAX_BYTES = 512_000

#: How long a first ctrl+c stays armed (batch 57). Short enough that
#: "twice in quick succession" is the only way through it, and it is also
#: how long the footer says so -- the label reverts on this timer, so the
#: window is something the screen shows rather than something the user has
#: to guess at.
QUIT_CONFIRM_S = 2.0

#: Where the turn worker's post-turn session wait is (ROADMAP_v3 §49, SS2
#: as amended in batch 265): between replies, where a message the user
#: sends is taken and gets a turn of its own, or inside a wake turn, where
#: it is refused as it is during any turn. None (`_wait_phase`'s default)
#: means the worker is not waiting at all.
_WAIT_IDLE = "idle"
_WAIT_WAKE = "wake"


class LoopEventMessage(Message):
    """One LoopEvent, forwarded from the worker thread to the UI thread.

    post_message is Textual's thread-safe hand-off; the worker never touches
    a widget directly.
    """

    def __init__(self, event) -> None:
        self.event = event
        super().__init__()


class LogRecordMessage(Message):
    """One WARNING+ log record, on its way to the transcript.

    A Message rather than a direct widget write because emit() is called
    from wherever the logging happened -- a research worker thread, the
    MCP bridge thread -- and post_message is the thread-safe hand-off,
    the same rule LoopEventMessage follows.
    """

    def __init__(self, text: str, role: str) -> None:
        self.text = text
        # A PALETTE ROLE, not a severity bool (batch 41, X2). It used to
        # be `is_error`, and the receiving branch chose between
        # write_error and write_system -- so every WARNING, the whole
        # reason this handler exists, rendered as `system`: dim italic,
        # indistinguishable from the harness announcing its own model
        # name. `themes.role_styles` has carried a `warning` style since
        # §26 and no transcript line had ever used it.
        self.role = role
        super().__init__()


class TranscriptLogHandler(logging.Handler):
    """Routes WARNING+ into the transcript.

    Exists because the TUI detaches the stderr handler (main.py): Textual
    owns the terminal, so a log line written there lands on top of the
    rendered screen, over the input bar and behind the panels, and
    vanishes at the next repaint. Dropping stderr fixes the corruption
    but would make every warning invisible until someone reads
    logs/app.log -- which is nobody, mid-run. This is the other half.

    WARNING and above only. INFO in a chat transcript is noise, and the
    rotating file already has it at full detail with timestamps.

    emit() must never raise: a logging handler that throws inside a
    Textual message pump takes the app down over a diagnostic.
    """

    def __init__(self, app: "VenastineApp") -> None:
        super().__init__(level=logging.WARNING)
        self._app = app

    def emit(self, record: logging.LogRecord) -> None:
        if getattr(record, "already_shown", False):
        return
        try:
            # getMessage(), not self.format(): the file handler owns
            # timestamps and logger names, and repeating them eats a
            # narrow transcript for no gain.
            text = f"[{record.levelname.lower()}] {record.getMessage()}"
            # Batch 91. The REASON, when the record carries an exception.
            # `logger.exception("Tool %s raised; ...")` puts the cause in
            # exc_info alone, so the transcript said a spawn had failed
            # and never why -- the why was "The service is temporarily
            # unavailable", which would have answered the question at once.
            # One line, not the traceback: the log file keeps that.
            failure = record.exc_info[1] if record.exc_info else None
            if failure is not None:
                text = f"{text} ({describe(failure)})"
            # Redacted, which this line never was: the log FILE has been
            # redacted at its formatter since #132, and this handler posted
            # the raw message beside it -- a warning interpolating a URL or
            # an exception reached the screen with its key intact. The same
            # rule as the file (owner decision), so the two places the
            # harness's own diagnostics go cannot disagree about a secret.
            #
            # AND THEY NO LONGER DO (batch 144). That last sentence
            # was false for forty-six days in two separate ways: this line
            # applied `redact_secrets` alone, which is the seven vendor
            # tokens, so a quoted password assignment reached the screen --
            # and it applied no value redaction at all, so the harness's
            # OWN stored value, the one thing SS61 calls unconditional,
            # was drawn here verbatim while app.log redacted it. One name
            # now, and `redact_diagnostic_text` is where the order and the
            # vocabulary are decided for all five sinks.
            self._app.post_message(LogRecordMessage(
                redact_diagnostic_text(text),
                "error" if record.levelno >= logging.ERROR else "warning",
            ))
        except Exception:  # noqa: BLE001 -- see the docstring
            pass


class PipelineEventMessage(Message):
    """One PipelineEvent, forwarded from the research worker to the UI
    thread (ROADMAP_v2 §22).

    A separate message from LoopEventMessage because they carry separate
    types (§22 P1) and arrive from separate workers. Same post_message
    hand-off: the worker never touches a widget directly.
    """

    def __init__(self, event) -> None:
        self.event = event
        super().__init__()


class StudyFinished(Message):
    """`/research --study run` or `judge` ended (ROADMAP_v3 §115, ME3,
    ME18): every cell ran or was graded, or one failed (`error`), or the
    user quit (`abandoned`). `command` is what goes on from there. No run
    rides on it: a study's cells are many runs, each stored, and their
    reports are graded from a packet rather than read here."""

    def __init__(self, case_file: str, error: BaseException | None = None,
                 abandoned: bool = False, action: str = "run",
                 held_out: bool = False) -> None:
        self.case_file = case_file
        self.action = action
        self.command = _study_command(action, case_file, held_out)
        self.error = error
        self.abandoned = abandoned
        super().__init__()


class ResearchFinished(Message):
    """A /research run ended. Carries the PipelineRun, or the exception.

    artifacts_ok (review §19-20 r4-3): the worker swallows artifact-write
    failures so a disk error cannot discard a completed run -- but the
    summary line must not then point the user at a 07_review.json that
    was never written.

    abandoned (#105): the user quit while the run was going. The worker
    stopped forwarding at its next event and closed the generator, which
    is §22's abandoned-generator path -- the record stays status='running'
    with every checkpoint it took, honestly neither complete nor failed.
    That is a third outcome, distinct from both: reporting it through the
    error branch would call the user's own quit a pipeline failure."""

    def __init__(self, run, error: BaseException | None,
                 artifacts_ok: bool = True, abandoned: bool = False) -> None:
        self.run = run
        self.error = error
        self.artifacts_ok = artifacts_ok
        self.abandoned = abandoned
        super().__init__()


class TurnFinished(Message):
    """The generator drained. Carries the exception if it raised, so the
    UI thread can report it -- see the note in _consume about why this is
    not left to Textual's worker-error path alone."""

    def __init__(self, error: BaseException | None = None) -> None:
        self.error = error
        super().__init__()


class SessionNote(Message):
    """A line the background-session wait loop needs written (§49, SS5).

    The loop runs on the turn worker, so it owns no widget; this is the
    same post-rather-than-touch split `TuiActivity` keeps. It carries a
    palette role rather than a rendered line because the two it writes
    are different voices: `wake` is the harness opening a turn, and
    `system` is the shell explaining that it has stopped waking.
    """

    def __init__(self, role: str, text: str) -> None:
        self.role = role
        self.text = text
        super().__init__()


class SessionWait(Message):
    """The turn worker began (or stopped) waiting on its background
    sessions (ROADMAP_v3 §97, UF1).

    Posted by `_wait_for_sessions` for the meter, which runs on the UI
    thread: the seconds between wake turns are the shell waiting, not the
    model writing, so the completion line's rate leaves them out. FIFO from
    the one worker, like SessionNote, so a wake turn's events always land
    after the `False` that resumes the clock for them.
    """

    def __init__(self, waiting: bool) -> None:
        self.waiting = waiting
        super().__init__()


class ConnectCodeReady(Message):
    """`/connect huggingface` has a device code to show (ROADMAP_v3 §79, HD5).

    Posted from the sign-in worker the moment Hugging Face answers, so the
    code is on screen while the same worker goes on to wait for approval.
    """

    def __init__(self, user_code, open_url, expires_in):
        super().__init__()
        self.user_code = user_code
        self.open_url = open_url
        self.expires_in = expires_in


class ConnectFinished(Message):
    """A sign-in ended, off the UI thread (ROADMAP_v3 §79, HD5).

    The credential travels to the UI thread so that ONE function --
    `_finish_connect` -- stores every key, beside the `/model` switch that
    follows it. It is never logged: the debug breadcrumbs name message
    types and never their fields (batch 78).
    """

    def __init__(self, preset, credential, error):
        super().__init__()
        self.preset = preset
        self.credential = credential
        self.error = error


class ChatgptAnswered(Message):
    """OpenAI's redirect reached this machine's listener (ROADMAP_v3 §83,
    CG5). Posted from the waiting worker so the UI thread -- which also owns
    the paste prompt -- decides, once, which answer completes the sign-in.
    The parameters carry the authorization code and are never logged."""

    def __init__(self, wait, params):
        super().__init__()
        self.wait = wait
        self.params = params


class DisconnectFinished(Message):
    """The ChatGPT plan's sign-out ended, off the UI thread (§83, CG9).
    `confirmed` is `chatgpt_auth.sign_out`'s answer: True, False or None."""

    def __init__(self, provider, confirmed, forgot, error):
        super().__init__()
        self.provider = provider
        self.confirmed = confirmed
        self.forgot = forgot
        self.error = error


class EmbedderProbeReady(Message):
    """The `/embedder` validation probe finished, off the UI thread.

    EffortLevelsReady's reason exactly: this is an HTTP call carrying the
    SDK's default timeout, and running it inline freezes the app until it
    returns. It carries the pair it was asked about rather than reading
    the app's state on arrival, because the user may have typed another
    command in the meantime and a probe must not report on a model nobody
    asked for.
    """

    def __init__(self, provider_name, model, dimension, error):
        super().__init__()
        self.provider_name = provider_name
        self.model = model
        self.dimension = dimension
        self.error = error


class EffortLevelsReady(Message):
    """The effort-level lookup finished, off the UI thread.

    For ANTHROPIC this is an HTTP call to the Models API carrying the
    SDK's default 600s timeout. Running it inline froze the entire TUI --
    no redraw, no input handling -- until it returned, and behind a
    black-holing proxy for the full timeout: exactly the unresponsiveness
    _cmd_research goes to worker lengths to avoid.

    `validate_only` distinguishes the startup check (is the level we
    restored from settings.json actually accepted?) from a user-issued
    /effort, because the two report differently.
    """

    def __init__(self, levels, error, requested, validate_only=False):
        self.levels = levels
        self.error = error
        self.requested = requested
        self.validate_only = validate_only
        super().__init__()


class OneShotFinished(Message):
    """A one-shot turn (/grill-me) ran to completion in the CURRENT
    thread via continue_conversation. Carries the final text, the
    exception if it raised, and every notice the turn raised.

    The notices are batch 16's #172 fix. continue_conversation drains
    _run() through run_to_completion(), which discards every non-final
    event -- so a compaction firing at this turn's boundary reached
    NEITHER route: no event, and a response field nothing read. §21's
    "no silent compaction, ever" failed on exactly one path, the one
    command whose subject is the state of the thread. Carried here so
    on_one_shot_finished can render them through the SAME branch the
    streaming path uses."""

    def __init__(self, text: str | None, error: BaseException | None = None,
                 notices=None):
        self.text = text
        self.error = error
        self.notices = list(notices or [])
        super().__init__()


class AgentStackChanged(Message):
    """The set of running agent-shaped runs changed (batch 59).

    Carries the WHOLE stack rather than a delta. The sink runs on the
    worker thread and the handler on the UI thread, so a message per
    push/pop would have the panel reassembling an order it did not
    observe; a snapshot cannot disagree with itself.
    """

    def __init__(self, stack, finished=()) -> None:
        super().__init__()
        # AgentRow records since §47, not (name, depth) tuples: a row
        # has to name a RUN for a click on it to mean anything.
        self.stack = list(stack)
        # ROADMAP_v3 §108 (PW4). The subagents that have ended, newest
        # first, each with its `status`. In the same message for the same
        # reason as the stack: a row leaves one list and joins the other
        # in one snapshot, never in two.
        self.finished = list(finished)


class SessionRowsChanged(Message):
    """The set of background sessions moved (§49, SS14).

    Carries every row, live and finished, exactly as the manager posted
    them -- `AgentStackChanged`'s snapshot rule, and for its reason: the
    sink runs on the manager's threads and the handler on the UI thread,
    so a delta would have the panel reassembling an order it never saw.

    FILTERED ON THE UI SIDE, not here. The panel shows the running
    sessions and the five most recent finished ones (SS14, amended in
    batch 258), and doing that in the handler keeps this message a
    faithful copy of what the manager said rather than a view of it --
    which is what lets a second reader be added without the first one's
    filter being in the way.
    """

    def __init__(self, rows) -> None:
        super().__init__()
        # ROADMAP_v3 §121 (SN1). The number comes along, because this
        # message can be handled out of the order it was posted in (see
        # `refresh_session_panel`).
        self.rows = shell_sessions.SessionRows(
            rows, getattr(rows, "generation", None))


class TuiSessions(shell_sessions.SessionActivity):
    """core/shell_sessions.py's sink, wired to the sidebar (§49, SS14).

    CALLED ON THE MANAGER'S OWN THREADS -- a supervisor thread finishing
    a session, a reader thread matching a line, the turn worker starting
    one -- so it touches no widget and posts instead, exactly as
    `TuiActivity` above and `_consume` do. `post_message` is the
    thread-safe half of the API.

    HOLDS NOTHING. `TuiActivity` keeps a stack because it is told about
    enter and exit separately and has to assemble the answer; the
    session manager hands over the whole set every time, so keeping a
    copy here would be a second writer of something already authoritative
    somewhere else.

    A RAISE HERE IS ALREADY CONTAINED by the manager (`_post` logs and
    carries on), which is why this can be plain: display machinery must
    not fail the session it describes.
    """

    def __init__(self, app) -> None:
        self._app = app

    def changed(self, rows) -> None:
        self._app.post_message(SessionRowsChanged(rows))

    def wake_ready(self, thread_id: str) -> None:
        """Nothing to draw. The turn worker's own `wait_for_wake` is what
        answers a ready batch (batch 97), and a panel that redrew here
        would be redrawing what `changed` already said."""


class TuiActivity(AgentActivity):
    """core/agent_activity.py's sink, wired to the sidebar.

    CALLED ON THE WORKER THREAD -- spawn_subagent opens its span inside
    registry.dispatch(), which is inside the loop generator this app
    drains in run_worker(thread=True). So this touches no widget and
    posts instead, exactly as _consume does; post_message is the
    thread-safe half of the API.

    CALLED ON SEVERAL WORKER THREADS SINCE §47 SLICE 8, and this docstring
    used to finish the paragraph above with "`self._stack` is read and
    written only here, under the worker's own serialisation". That was
    true and measured for as long as one agent ran at a time. NA9 makes
    two children of one response peers, so both halves of the claim went:
    still only here, no longer serialised.

    ALL THREE MUTATORS REBUILD OR APPEND, WHICH IS WHAT MAKES A LOCK THE
    FIX rather than a nicety. `exit` and `bind` are read-rebuild-assign,
    so two of them at once each filter the list they read and the second
    assignment wins -- resurrecting the row the first removed. That is a
    row describing a finished run left on screen for the session, which is
    exactly the failure `span()`'s `finally` is structural to prevent,
    reached from the other side. `enter`'s append races them the opposite
    way: appended to the list the rebuild already copied, and lost.

    THE POSTED STACK IS A SNAPSHOT, never the live list. The UI thread
    stores `message.stack` and iterates it; handing it the object this
    object goes on appending to makes the worker a second writer of what
    the UI thread is reading. Cheap -- these lists hold at most root plus
    SUBAGENT_MAX_DEPTH times SUBAGENT_MAX_PARALLEL rows.

    The stack is kept HERE rather than on the app because the enter/exit
    pairing is this object's business: the app holds what it was last
    told to draw, which is a different question and one the UI thread
    owns.
    """

    def __init__(self, app) -> None:
        self._app = app
        self._stack: list = []
        # ROADMAP_v3 §108 (PW4). Subagents that ended, newest first, capped
        # at what the panel shows. Kept here, beside the stack they leave,
        # because `exit` is the only place that knows both the row and how
        # its run ended.
        self._finished: list = []
        # Guards the three mutators against each other. Plain Lock, not
        # RLock: none of them calls another, and `_post` is deliberately
        # outside the held region.
        self._lock = threading.Lock()

    def enter(self, span) -> None:
        with self._lock:
            self._stack.append(
                AgentRow(span.name, span.depth, span.id,
                         call_id=span.call_id,
                         # Slice 8. The panel orders by lineage now, so
                         # the row has to carry one. Already on the span
                         # since batch 67; this is the one hop that was
                         # missing between the two.
                         parent_id=span.parent_id))
            snapshot, finished = list(self._stack), list(self._finished)
        self._post(snapshot, finished)

    def exit(self, span, ok=True) -> None:
        # BY ID since §47, and that retires a workaround rather than
        # changing a policy. This used to remove the LAST entry matching
        # (name, depth), because two spans can legitimately share both
        # across one turn -- a goal turn spawning `explore` twice -- and
        # the sink had no way to tell them apart. Removing the wrong one
        # left the panel one row off for the rest of the run, and now
        # there is no wrong one to remove.
        #
        # Slice 8 is what makes the by-id removal load-bearing rather than
        # merely correct: two runs of one agent open as PEERS, either able
        # to finish first, is the ordinary case now.
        #
        # §108 (PW4). A SUBAGENT's row is kept, marked by how its run
        # ended: one a tool call started, which is what `call_id` says.
        # A research pass has a row of its own in the research panel that
        # opens it, and the harness's runs -- compaction, the reviewer --
        # are not what anyone asked to see finish.
        with self._lock:
            gone = [row for row in self._stack if row.span_id == span.id]
            self._stack = [row for row in self._stack
                           if row.span_id != span.id]
            if gone and gone[0].call_id is not None:
                ended = replace(gone[0], status="done" if ok else "failed")
                self._finished = ([ended] + self._finished)[
                    :PANEL_FINISHED_SHOWN]
            snapshot, finished = list(self._stack), list(self._finished)
        self._post(snapshot, finished)

    def bind(self, span_id, thread_id) -> None:
        """That run's thread exists; give its row an address (§47).

        Rebuilt rather than mutated because AgentRow is frozen, for
        AgentSpan's reason: these records are posted to the UI thread
        and read there, so a mutable one would be a second writer of
        the stack.

        Silently does nothing for a span that has already exited, which
        is reachable: a run whose thread is created as the app is being
        torn down. A row that is gone needs no address.
        """
        with self._lock:
            self._stack = [
                replace(row, thread_id=thread_id) if row.span_id == span_id
                else row
                for row in self._stack
            ]
            snapshot, finished = list(self._stack), list(self._finished)
        self._post(snapshot, finished)

    def _post(self, snapshot: list, finished=()) -> None:
        """Hand the UI thread one snapshot. Called outside the lock.

        Outside deliberately: `post_message` reaches Textual's own
        machinery, and holding this object's lock across another
        subsystem's call is how a lock ordering nobody wrote down comes
        into existence.
        """
        self._app.post_message(AgentStackChanged(snapshot, finished))


def _redacted_command(row) -> str:
    """One session's command, through the real output policy (§49).

    REDACTED THROUGH THE REAL POLICY, named for the tool that started the
    session, exactly as core/session_wake.py renders the same command for
    the model. A modal and a sidebar are display surfaces like any other,
    and a command carrying a secret does not become safe by being shown
    to the person who typed it.

    ONE PRODUCER for the picker and the panel, because they draw the same
    command at two widths and a second call site is how one of them comes
    to skip the policy.
    """
    tool = session_wake.TOOL_FOR_KIND.get(row.kind, "shell_background")
    return check_output_policy(tool, {"command": row.command})["command"]


#: How many finished sessions the sidebar keeps under the running ones
#: (SS14 as amended in batch 258; the owner's choice of five). The
#: manager keeps twenty (`_FINISHED_KEPT`), so this is a view of what it
#: holds and never a reason for it to hold more.
PANEL_FINISHED_SHOWN = 5


def _answers_yes(question) -> bool:
    """Whether `question()` answers True -- and False when asking raises,
    which a panel does before it is mounted and while it is torn down
    (ROADMAP_v3 §108, the sidebar's clock). `is True`, so a stand-in that
    answers with a mock is not taken for a panel with a running row."""
    try:
        return question() is True
    except Exception:  # noqa: BLE001 -- not mounted yet, or torn down
        return False


def _panel_outcome(row) -> tuple[str, str]:
    """A session's `(status, outcome)` for the panel: how it ended, in as
    few cells as say it.

    `done` is an exit of 0 and nothing else. A non-zero code, a kill, a
    timeout and a start that failed are all `failed`, and the outcome
    text tells them apart -- the code itself where there is one, because
    `2` and `137` are what a person would go and look up.
    """
    if row.state in shell_sessions.LIVE_STATES:
        return "running", ""
    if row.state == shell_sessions.EXITED \
            and row.kind == shell_sessions.KIND_SUBAGENT:
        # ROADMAP_v3 §100. A background subagent that returned answered;
        # one whose run raised failed, and `1` is not a code anyone looks
        # up -- it is `_run_subagent`'s word for "raised". One that ran out
        # of steps returned too, and is not done.
        if row.return_code != 0:
            return "failed", "error"
        return ("failed", "unfinished") if row.stopped_early else ("done", "")
    if row.state == shell_sessions.EXITED:
        if row.return_code is None:
            return "failed", "exited"
        return ("done" if row.return_code == 0 else "failed",
                str(row.return_code))
    return "failed", {shell_sessions.KILLED: "killed",
                      shell_sessions.TIMED_OUT: "timed out",
                      shell_sessions.FAILED: "failed"}.get(row.state,
                                                           row.state)


def _panel_rows(rows) -> list[dict]:
    """`SessionRow`s as the session panel's rows (SS14).

    EIGHTEEN COLUMNS, so the label is the id and as much of the command
    as fits -- the widget elides, and what it elides from has to be the
    part that identifies the session rather than a prefix of `docker`.
    A monitor's match count rides along when there is one, because "it
    has matched something" is the whole reason a monitor is on screen.
    A finished row adds its `status` and `outcome` (`_panel_outcome`),
    which the widget fits before the command.

    Module-level beside `_kill_rows`, for its reason.
    """
    out = []
    for row in rows:
        matches = (f" {row.match_count}✓"
                   if row.kind == "monitor" and row.match_count else "")
        # ROADMAP_v3 §100. A background subagent's row leads with WHICH
        # agent, then its task: the task is the `command` it was given, and
        # two children of one turn often share an agent and differ only
        # there.
        named = (f" {row.agent}:"
                 if row.kind == shell_sessions.KIND_SUBAGENT and row.agent
                 else "")
        status, outcome = _panel_outcome(row)
        out.append({"id": row.id,
                    "label": (f"{row.id}{matches}{named} "
                              f"{_redacted_command(row)}"),
                    "status": status, "outcome": outcome})
    return out


def _kill_rows(rows) -> list[dict]:
    """`SessionRow`s as the kill picker's `{id, label}` pairs (§49, SS2).

    Module-level so a test can build the labels without an app, and so the
    screen stays a screen: tui/screens.py imports no core module, and
    teaching it to redact would be the first.
    """
    out = []
    for row in rows:
        command = _redacted_command(row)
        elapsed = max(0, int(time() - row.started_wall))
        # §100: a background subagent says which agent, as its panel row
        # does.
        kind = (f"{row.kind} {row.agent}"
                if row.kind == shell_sessions.KIND_SUBAGENT and row.agent
                else row.kind)
        out.append({
            "id": row.id,
            # The id leads: it is what `/kill <id>` and the model's own
            # `shell_kill` both take, so the picker teaches the name of
            # the thing it is stopping.
            "label": f"{row.id}  {kind}  {elapsed}s  {command}",
        })
    return out


class VenastineApp(App):
    """Chat + research shell."""

    CSS_PATH = "app.tcss"
    TITLE = "Venastine Research Harness"
    _WORKERS_THAT_PRINT_THEIR_OWN_FAILURE = frozenset(
        {"research", "agent-turn", "one-shot"}
    )

    BINDINGS = [
        # Batch 57. TWO bindings on one key, and `check_action` decides
        # which is live -- textual's dynamic-actions path, and the only
        # way to relabel a footer entry, since a Binding's description is
        # fixed at class definition. The armed one is listed FIRST so it
        # claims the slot the moment it is enabled (`active_bindings` is a
        # dict keyed by KEY, first writer wins).
        #
        # `priority=True` on both, and it is what makes ctrl+c work at
        # all: `Input` and `TextArea` bind ctrl+c to `copy`, the prompt
        # holds focus almost always, and an ordinary app binding loses to
        # the focused widget -- measured, `("ctrl+c", "quit")` fired under
        # NEITHER text box. It also loses under a modal, which blocks
        # non-priority app bindings outright. The cost of the flag is that
        # it takes the copy away too, which is why `_copy_selection` gives
        # it back; see `action_arm_quit`.
        Binding("ctrl+c", "confirm_quit", "Press again to quit",
                priority=True),
        Binding("ctrl+c", "arm_quit", "Quit", priority=True),
        ("ctrl+t", "pick_thread", "Threads"),
        # §26. ctrl+l, NOT ctrl+k: the prompt binds ctrl+k to a
        # delete-to-end-of-line and it holds focus almost always, so a
        # ctrl+k binding here would be shadowed -- pressing it would
        # silently delete the rest of the typed line instead. Still true
        # after batch 54 swapped Input for TextArea: BOTH bind ctrl+k,
        # and neither binds ctrl+l, which App and Footer also leave free
        # (D22: verified against the installed version, not assumed --
        # re-verified when the pin moved to 8.2.8, unchanged).
        ("ctrl+l", "show_claims", "Claims"),
        # §47. The keyboard route to what the sidebar offers on a
        # click, because the sidebar is deliberately not focusable
        # (batch 59 refused a tab stop and refused to take the arrows).
        #
        # ctrl+g, and the letter was chosen by ELIMINATION rather than
        # by taste. `TextArea` claims a/c/d/e/f/k/u/v/w/x/y/z and the
        # prompt holds focus almost always; `App` claims ctrl+c and
        # ctrl+q; textual claims ctrl+p for the palette; and this app
        # already holds ctrl+t, ctrl+l and ctrl+up/down. Measured off
        # the installed version, not assumed (D22).
        ("ctrl+g", "pick_agent", "Runs"),
        # §49 (SS2). The one control that stays usable while background
        # sessions are blocking input, so it has to be a KEY rather than
        # only a command: `/kill` is typed into the prompt, and the prompt
        # is where the block is felt.
        #
        # ctrl+b, chosen by ELIMINATION like ctrl+g and ctrl+l before it,
        # measured against the installed textual (8.2.8, D22) rather than
        # assumed. `TextArea` claims a/c/d/e/k/u/v/w/x/y/z and the prompt
        # holds focus almost always; `App` claims ctrl+c and ctrl+q;
        # textual claims ctrl+p for the palette; `PromptInput` claims
        # ctrl+j for its newline; this app already holds ctrl+t, ctrl+l,
        # ctrl+g and ctrl+up/down. Of what is left, ctrl+h/i/j/m ARE
        # backspace, tab, LF and CR at the terminal and can never be
        # bound, and ctrl+s/ctrl+q are software flow control. That leaves
        # b, n, o and r -- and b is the only one that also says what it
        # does.
        ("ctrl+b", "kill_session", "Stop"),
        # §47. Escape leaves the read-only thread view, and check_action
        # keeps it OFF at every other moment -- the prompt binds escape
        # to dismissing the slash panel, and a live app binding would
        # shadow it. One rule, and it never surprises: escape always
        # means "back to the conversation", never "up one level", which
        # is what the crumb's clickable segments are for.
        Binding("escape", "close_thread_view", "Back", show=False),
        # ROADMAP_v3 §61 (CN8). The SECOND app-level binding on escape,
        # and the pair works the way the ctrl+c pair does: whichever
        # `check_action` refuses with False gives up the slot, so one
        # key reaches two actions without either shadowing the other.
        #
        # NOT priority=True. The prompt binds escape to dismissing its
        # suggestion panel and gates that with check_action -- "with no
        # panel open they are the keys they have always been: tab moves
        # focus, escape reaches whoever wants it" -- so this IS whoever
        # wants it, and taking priority would break the panel instead.
        #
        # The resulting rule is still one sentence: escape means back to
        # the conversation. Closing a read-only view and stopping a turn
        # that is running are both that.
        Binding("escape", "cancel_turn", "Stop", show=False),
        # Batch 63. ctrl+UP/DOWN, and the pair was chosen by
        # elimination rather than by taste. ctrl+p is textual's
        # COMMAND_PALETTE_BINDING, bound priority=True, and the
        # palette is enabled on purpose here -- `watch_theme` exists
        # because it sets App.theme directly. Relocating it to
        # ctrl+shift+p is still wrong, though the reason narrowed
        # when the pin moved: that chord is indistinguishable from
        # ctrl+p without the kitty protocol, which textual turned on
        # in its LINUX drivers alone until 6.6.0 added the Windows
        # one. It would have deleted the palette on Windows; it now
        # makes it depend on the terminal, which is not better.
        #
        # The plain arrows were the other candidate and are already
        # spoken for twice -- cursor movement in a box batch 54 made
        # multi-line, and the suggestion panel's highlight since 55.
        # A third meaning gated on the cursor being at line 1 is the
        # shell convention and would have been the third.
        #
        # Free, measured off `screen.active_bindings` with the prompt
        # focused, which is App, Screen and TextArea's forty-odd
        # editing keys in one list rather than a docs page.
        ("ctrl+up", "recall_previous", "Previous"),
        ("ctrl+down", "recall_next", "Next"),
    ]

    # Set by exit(); consulted by the blocking ask paths (review §19-20
    # r1-1: a walk that re-arms AFTER the one-shot channel release must
    # not park a non-daemon worker on a queue nobody will ever answer),
    # by _forwarding (#105), and by the timeout narration. A CLASS
    # attribute so a bare-instance seam built with __new__ -- which three
    # test files use for exactly this callback logic -- reads False
    # instead of raising.
    _shutting_down = False

    # Batch 57's quit gesture. CLASS attributes for `_shutting_down`'s
    # reason, and read by `check_action`, which textual calls while the
    # footer is composing -- before anything of ours has run.
    _quit_armed = False
    _quit_timer = None

    # §49 (SS6). Whether the "stop what is running?" prompt is already up,
    # so a second confirm-quit goes rather than stacking another copy of
    # it. A CLASS attribute for the reason the two above are: bare-built
    # apps across the suite reach `quit_with_sessions` without __init__
    # having run the way a mounted app's does.
    _quit_asking = False

    # Batch 84. The config key whose write is waiting for this turn to end
    # before the harness relaunches, or None. A CLASS attribute for
    # `_shutting_down`'s reason -- the `_busy` setter reads it, and that
    # setter runs on bare-built apps across the suite.
    _pending_restart = None

    # Batch 265 (SS2 as amended). The post-turn session wait's phase
    # (`_WAIT_IDLE`, `_WAIT_WAKE`, or None when the worker is not waiting)
    # and the message the user sent while it was idle, which the wait hands
    # to a turn of its own once the worker is free. Both change under
    # `_wait_lock`, because the UI thread takes a message on the strength
    # of the phase and the worker starts a wake on the strength of the
    # message, and those two decisions must not cross. CLASS attributes for
    # `_shutting_down`'s reason -- bare-built apps run the wait loop and the
    # submit handler across the suite -- with a class-wide lock that
    # __init__ replaces with the instance's own.
    _wait_phase = None
    _handed_message = None
    _wait_lock = threading.Lock()

    # §79 (HD5). The stop signal of the one sign-in that may be waiting for
    # approval, or None. A CLASS attribute for `_shutting_down`'s reason:
    # `on_unmount` and `exit()` stop it, and both run on bare-built apps
    # across the suite.
    _connect_wait = None

    # Batch 61. CLASS-level defaults, so an app built with __new__ and
    # no __init__ -- four tests do exactly that, to exercise one method
    # against a handful of injected attributes -- can assign `_busy`
    # without an AttributeError. Transcript._styles' rule applied to
    # state instead of to styling: a bare object degrades to doing
    # nothing, because there is no screen to paint and no clock worth
    # keeping.
    _busy_state = False
    _meter = None
    _meter_timer = None
    _meter_last = None
    _last_turn_elapsed = None
    _last_turn_generating = None
    _turn_output_tokens = None
    _history = None
    # ROADMAP_v3 §61 (CN9). The live turn's CancelToken, or None between
    # turns. A CLASS attribute for `_pending_restart`'s reason: the
    # binding's check_action reads it, and that runs on bare-built apps
    # across the suite.
    #
    # THIS, not `_busy`, is what the binding asks. `_busy` is also true
    # through the post-turn session wait, where SS2 keeps ctrl+b
    # reachable precisely so the user can stop what is running there --
    # a second key meaning something adjacent would make neither clear.
    _cancel = None
    # ROADMAP_v3 §109 (LC1). Launch and in-session provenance for provider,
    # model and effort, updated on restore, /model, /effort and effort
    # validation fallback so `/doctor` stays truthful without guessing from
    # combined launch flags.
    _provider_origin: str | None = None
    _model_origin: str | None = None
    _effort_origin: str | None = None

    def __init__(self, provider_name: str = DEFAULT_PROVIDER,
                 model: str = None, settings: dict | None = None,
                 cli_pinned: bool = False,
                 startup_notices: "list[str] | None" = None,
                 effort: str | None = None, effort_pinned: bool = False,
                 launch_thread: UUID | None = None,
                 launch_refs: "list[str] | None" = None,
                 provider_origin: str | None = None,
                 model_origin: str | None = None,
                 effort_origin: str | None = None,
                 launch_setup: str | None = None):
        super().__init__()
        # ROADMAP_v3 §101. What this launch's command line asked for beyond
        # the pair: the conversation to open (LF2) and the threads to
        # reference (--ref), both acted on at mount, where there is a
        # transcript to say what became of them. Before §101 the TUI
        # branch received neither and dropped both without a word.
        self._launch_thread = launch_thread
        self._launch_refs = list(launch_refs or ())
        # Batch 121. Lines main() established before this screen existed
        # and that the app cannot recompute -- a file it created, a
        # terminal it could not free. COPIED, because the caller's list is
        # still being appended to right up to the run() call and a shared
        # reference would read whatever it ended as.
        self._startup_notices = list(startup_notices or ())
        # §79 (HD5). Per instance; `/connect cancel`, the unmount and every
        # exit stop it, because the wait runs on a non-daemon worker thread
        # that would otherwise hold the process open until the code expired.
        self._connect_wait = None
        # ROADMAP_v4 §178. What the guided installer opens on at mount --
        # "first", "update", "asked" or None -- and the one that is open.
        self._launch_setup = launch_setup
        self.setup = None
        self.provider_name = provider_name
        self.model = model or config.MODEL_NAME
        self._settings = settings or {}
        # §43 (RM3). Whether --provider/--model named this launch's pair.
        # main.resolve_runtime_defaults has already collapsed the flags
        # into the resolved values above, so the app cannot tell by
        # looking; a flag is an instruction for THIS launch and outranks
        # anything remembered.
        self._cli_pinned = cli_pinned
        # Resolved here rather than in on_mount, unlike the theme: this
        # one depends on nothing the mount does, and doing it now means
        # the banner, refresh_status and the first turn cannot disagree
        # about which pair the session is on. Sets _model_restored, which
        # the banner reads so a restored pair is stated rather than
        # guessed at (#138's rule).
        self._provider_origin = provider_origin
        self._model_origin = model_origin
        self._model_restored = False
        self.provider_name, self.model = self._startup_model()
        if self._model_restored:
            self._provider_origin = "remembered /model"
            self._model_origin = "remembered /model"
        # #138, corrected in batch 44. Launch-time provider findings for
        # the pair this session will ACTUALLY use.
        #
        # COMPUTED HERE, AFTER _startup_model(), and not handed down from
        # main(). main() resolves its pair before the app exists and froze
        # the list at that moment, so a session that restored a remembered
        # /model pair (§43, RM3) reported the CONFIG provider's missing key
        # directly under a banner naming the restored one -- and with only
        # the restored provider in providers.json it announced "Unknown
        # provider: ANTHROPIC" and then ran perfectly well on OpenRouter.
        # The order is what makes this the only correct site: the restore
        # is early enough to fix the banner and far too late to fix a list
        # main() has already built.
        #
        # A pre-mount print would vanish under Textual's screen and
        # TranscriptLogHandler attaches only at mount, so on_mount is still
        # the one route that reaches a user. Empty list is the healthy case
        # and stays silent.
        import credentials

        self._startup_warnings = credentials.provider_startup_issues(
            self.provider_name)
        # §79. A hosted session starts with nothing connected BY DESIGN,
        # and its remedy is a command rather than a file, so the file-shaped
        # warnings give way to the banner `_hosted_banner` writes.
        if hosted.is_hosted() and not model_connect.connected_providers():
            self._startup_warnings = []
        tui_settings = self._settings.get("tui", {})
        # RAW, not themes.resolve()'d, because this is half the staleness
        # key the remembered theme is recorded against (see
        # _startup_theme). None -- "settings.json names no theme" -- has
        # to stay distinguishable from an explicit "dark-plain", or
        # ADDING tui.theme to a settings file would fail to re-assert
        # itself against an older /theme.
        self._settings_theme = tui_settings.get("theme") or config.THEME
        self._theme_name = themes.resolve(self._settings_theme)
        # Armed at the END of on_mount. App.theme is a Reactive with init
        # on, so its watcher fires during mount as well as on a user's
        # choice, and an unarmed flag is what keeps a launch that
        # selected nothing from writing a store entry.
        self._theme_persisting = False
        # Whether the last remembered theme reached disk. Read by /theme
        # so its confirmation cannot claim a save that failed.
        self._theme_remembered = False
        self._animations = tui_settings.get(
            "animations", config.ANIMATIONS)
        # §38 (O6). Render a turn's reasoning inline, or collapse it to the
        # animated one-line indicator. Defaulted HERE rather than in
        # config.yaml, following `animations` immediately above: config.yaml
        # holds no TUI values and is plain-values-only. /thinking flips it
        # for the session and persists nothing, matching /effort.
        self._show_thinking = tui_settings.get(
            "show_thinking", config.SHOW_THINKING)
        # Batch 25 (#139): tui.effort still wins INSIDE the TUI -- it
        # predates the top-level key and changing its meaning would
        # surprise existing configs -- then the universal key, then the
        # config floor (now "high").
        #
        # ROADMAP_v3 §101 (LF1): an --effort FLAG outranks all three for
        # this launch, as RM3 lets a pinned --provider/--model outrank a
        # remembered /model choice -- a flag is an instruction about now.
        # `effort` is main.resolve_effort's answer, so "auto" has already
        # become None there and means off here exactly as in the CLI.
        self._effort_pinned = effort_pinned
        self._effort_origin = (
            effort_origin
            if effort_origin is not None
            else ("--effort flag" if effort_pinned else None)
        )
        if effort_pinned:
            self.effort = effort
        else:
            self.effort = (tui_settings.get("effort")
                           or self._settings.get("effort")
                           or config.DEFAULT_EFFORT)
        # Whether a HUMAN named this level. The mount-time validation
        # below exists as early feedback for a deliberate persisted
        # choice (§16: tui.effort used to be trusted as-is and 400 every
        # turn); a default-derived level is not that -- it validates at
        # call time like every non-TUI caller, where effort_for drops an
        # unsupported one with a naming warning. Probing a default here
        # instead would fire the fallback WARNING on every launch for
        # models without a known table, breaking #138's healthy-mount
        # silence for users who never asked about effort at all.
        # A flag that named a level is a human's choice too (LF1); one
        # that said auto named nothing to validate.
        self._effort_named = (self.effort is not None if effort_pinned
                              else bool(tui_settings.get("effort")
                                        or self._settings.get("effort")))
        # §23 slice 2. Validated at load by config_loader against
        # TODO_POSITIONS, so an unknown value never reaches here.
        self._todo_position = tui_settings.get(
            "todo_position", config.TODO_POSITION)

        self._memory: ConversationMemory | None = None
        # ROADMAP_v3 §97 (UF6, UF9). What `/usage` shows: every call this
        # thread caused since it was opened, by source and model. On the
        # app, not the memory, because a /research run started before the
        # first turn is the thread's too, and the memory is not built until
        # that turn (see `memory`). Replaced in the setter, which is every
        # way the thread changes; every thread worker counts into the
        # ledger current when it starts (`run_worker`).
        self._usage = usage_view.UsageLedger()
        # The transcript, held rather than re-queried. See the `_transcript`
        # property and on_mount; None until mounted, which is the state
        # every test that builds this app without a pilot is in.
        self._transcript_widget: Transcript | None = None
        # §47's viewer. Held for the same reason the transcript is (batch
        # 66): the poll below writes from a timer callback, which can
        # fire while a modal is up, and `query_one` searches the ACTIVE
        # screen. None until mounted.
        self._thread_view_widget: Transcript | None = None
        self._session_view_widget: Transcript | None = None
        self._call_view_widget: Transcript | None = None
        self._crumb_widget: ThreadCrumb | None = None
        self._pane_widget = None
        # The sidebar usage line and the raven, held for the transcript's
        # reason (batch 66): on_loop_event_message touches both on EVERY
        # event, and a permission_request event is handled after the worker
        # has already pushed the modal it announces (post_message only
        # enqueues; the push is a direct loop callback), so the very first
        # gated call of a session died in refresh_usage_line with
        # NoMatches. None until mounted, like the four above.
        self._usage_widget: UsageLine | None = None
        # ROADMAP_v3 §53, held for the same reason, and refreshed from the
        # same per-event path at most once a second (`_network_drawn_at`).
        self._network_widget: NetworkLine | None = None
        self._network_drawn_at = 0.0
        self._raven_widget: RavenPanel | None = None
        # Goal banner, checklist and research progress, held for the same
        # reason: refresh_goal_banner/refresh_todo_panel run off notice
        # events (postable mid-modal), and on_pipeline_event_message
        # touches the progress widget while an attended-review modal can
        # be open. None until mounted, like the five above.
        self._goal_widget: GoalBanner | None = None
        self._todo_widget: TodoPanel | None = None
        self._progress_widget: ResearchProgress | None = None
        # What the viewer is showing, or None when it is closed.
        # THE ONE FACT that says whether the viewer is open; everything
        # else -- the switcher's `current`, the crumb's rows, the
        # prompt's disabled flag, whether escape is bound -- is derived
        # from it, so they cannot drift into disagreeing.
        #
        # §49 (SS14) WIDENED IT to hold a background session as well as
        # a stored thread, which is what the roadmap's adopted default
        # said to do and is worth saying why: a second flag beside it
        # would be a second answer to "is the viewer open", and the two
        # could be true at once -- the exact drift the paragraph above
        # exists to prevent, reached by adding a fact rather than by
        # letting one get stale. A UUID is a thread; a tuple is a
        # session, `(_VIEW_LIVE, session id)` while this process still
        # holds it and `(_VIEW_STORED, call id)` when it is rebuilt from
        # the archive. `_viewing_thread` and `_viewing_live_session` are
        # the two accessors that ask, so nothing else type-sniffs.
        #
        # §55 (TR10) ADDS A THIRD TAG, `(_VIEW_CALL, call id)`, for one
        # tool call. It needed no new accessor: `_viewing_thread` is
        # already None for any tuple and `_viewing_live_session` already
        # tests the tag, so the poll stays off it by the rule that was
        # written for a rebuilt session (TR11).
        self._viewing = None
        self._view_timer = None
        # How many ARCHIVE entries the viewer last drew, which is what the
        # poll compares against. Not the pane's own entry count: the two
        # differ whenever the paint drops something (a reasoning span with
        # /thinking off) or adds something (the empty-run placeholder), and
        # a repaint on every tick fights the reader's scroll position.
        self._viewed_entries = 0
        # ROADMAP_v3 §108 (PW2). What the viewer drew of the viewed run's
        # step in progress, from its live record: (step, text end,
        # thinking end), or None when nothing of it is drawn.
        self._viewed_live = None
        # §108. The sidebar's one clock: the spinner, and a running pass's
        # elapsed and waiting figures. Running only while a panel has a
        # running row.
        self._sidebar_timer = None
        self._sidebar_frame = 0
        # §47. Spawn call id -> the thread that call created, as TEXT
        # both sides, because it arrives from style metadata.
        #
        # ONE map, THREE sources, and they are three because a spawn
        # line outlives every one of them individually:
        #
        #   the agent stack   while the child RUNS -- its span carries
        #                     the call and its bound thread, so the
        #                     line opens before the result comes back.
        #   the tool result   after it finishes, which is when the span
        #                     is gone and the row with it.
        #   child_threads()   on a REPLAY, where neither ever happened
        #                     in this process.
        #
        # Per-thread state: `reset()`'s list, since the keys are call
        # ids of one conversation's calls.
        self._spawn_threads: dict = {}
        # §49 (SS14). Start-call id -> the session that call created, as
        # TEXT both sides, for `_spawn_threads`' reason.
        #
        # ONE SOURCE, not three, and the asymmetry is the point: the
        # tool result names the session in the same step the call was
        # made (D20), so there is no window like a spawn's where the
        # line exists and the target does not. What a spawn needs the
        # other two sources for -- a run still going, and a replay --
        # a session answers differently: the manager holds the live one
        # and the archive rebuilds the finished one, both keyed by the
        # call id the LINE already carries. So this map is an
        # optimisation for the common case, never the only route, and
        # `open_session_call` works with it empty.
        #
        # Per-thread state: `reset()`'s list, beside `_spawn_threads`.
        self._session_calls: dict = {}
        self._permission_channel: queue.Queue | None = None
        # Batch 265: this app's own, rather than the class-wide default
        # bare-built apps share.
        self._wait_lock = threading.Lock()
        # Batch 61. BEFORE the `_busy` assignment below, which is a
        # property setter now and drives this object.
        self._meter = meters.TurnMeter()
        self._meter_timer = None
        self._meter_last = None
        #: The last finished turn's active seconds, stashed by the
        #: setter for the exit handler that writes the line. The
        #: setter owns the CLOCK; saying so in the transcript stays
        #: at the exits, because `_busy` is also cleared on paths
        #: where no turn ever ran.
        self._last_turn_elapsed = None
        #: The same turn's seconds with no tool running and no session
        #: wait: the completion line's rate divides by this, `took` by
        #: the one above (ROADMAP_v3 §97, UF1).
        self._last_turn_generating = None
        #: The finished turn's OUTPUT tokens, off the terminal
        #: response. None where the provider reports no usage, which
        #: is twelve of the fifteen configured ones -- and None is
        #: why the completion line can decline to claim a count
        #: instead of printing a zero.
        self._turn_output_tokens = None
        # Batch 63. The prompts submitted this session. Session-scoped
        # and in memory: it records what the PERSON typed rather than
        # what a thread holds, so it survives /new and /resume -- a
        # misfire bad enough to start a new thread is exactly when the
        # text is wanted back.
        self._history = history.PromptHistory()
        self._busy_state = False
        # §18 session-scoped active agent (/agent switch). None = default
        # harness. Applies to subsequent turns until switched or cleared.
        self.active_agent = None
        # §19 K5: active skills, session-scoped and unpersisted, matching
        # /agent rather than /goal. A skill is a working-mode choice, not
        # a property of the thread -- switching threads keeps them, and a
        # new session starts clean. A LIST, not a set: activation order is
        # the order the bodies are pinned in.
        self.active_skills: list = []
        # §26. What /claims reads. `_last_run` is the finished
        # PipelineRun, which carries the claims with their full metadata;
        # `_live_claims` is the partial picture assembled from events
        # while a run is still going, so /claims answers during a run
        # rather than only after. The last ANSWER is deliberately not
        # here: /copy last reads Transcript.last_answer(), because a
        # field beside the entry log is a second writer that has to be
        # kept in step and was not.
        self._last_run = None
        self._live_claims: dict = {}
        # Chat-mode tool_call id -> name, so a failed tool_result can be
        # rendered as `✗ {tool} {error}` like research does (orchestrator
        # keeps an identical map per pass). Cleared per turn in
        # on_turn_finished; unbounded growth here would be a leak on a
        # long-lived app.
        self._tool_names: dict = {}
        # §41 (X4). call id -> (name, params, pre-image) for a `write`
        # or an `edit`, captured at tool_call_start because that is the
        # last moment the file still holds what the call is about to
        # replace. Cleared alongside _tool_names in both the places
        # that clear it; a per-turn map that outlives its turn is a
        # leak on an app that stays open for hours.
        self._file_calls: dict = {}
        # #239. Whether this session has already said, on screen, that a
        # turn's text had terminal control sequences removed. Once per app,
        # because what the user needs is to know it happens; every turn's
        # count goes to the log either way.
        self._strip_said = False
        # Batch 59. The sidebar's view of who is running. `_agent_stack` is
        # what the panel was last told to draw and is touched ONLY on the
        # UI thread, in on_agent_stack_changed; the sink that feeds it
        # keeps its own copy on the worker side. One writer each.
        self._agent_stack: list = []
        # §108 (PW4). The finished subagents the panel keeps, as the sink
        # last posted them.
        self._agent_finished: list = []
        self._activity = TuiActivity(self)
        # §49 (SS14). The session manager's sink. Registered at
        # mount and dropped at unmount, because it is PROCESS-wide
        # state (`shell_sessions.sessions` is a module singleton)
        # while this object is one app: a sink left behind would
        # post into a dead app, which is what the suite does every
        # time it mounts a second one.
        self._session_sink = TuiSessions(self)
        # ROADMAP_v3 §121 (SN1): the newest snapshot the session panel
        # has drawn, so an older one handled after it is not drawn.
        self._session_rows_drawn = 0
        self._session_panel_widget: SessionPanel | None = None

    # -- layout --------------------------------------------------------------

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal():
            with Vertical(id="main"):
                yield GoalBanner(id="goal-banner")
                # §23 slice 2. Composed into one of three slots per
                # `tui.todo_position`. The widget hides itself when the list
                # is empty, so an unused slot costs nothing -- but the SLOT
                # is chosen once at mount, because moving a mounted widget
                # between containers to follow a setting nobody changed
                # mid-session is machinery with no user.
                if self._todo_position == "top":
                    yield TodoPanel(id="todo-panel")
                # §47. The trail, above whichever pane is showing.
                # Hidden until the viewer opens, GoalBanner-style.
                yield ThreadCrumb(id="thread-crumb")
                # §47. A SWITCHER rather than a modal, and the sidebar
                # is why: it lives outside #main, so it stays live and
                # interactive while a stored thread is on screen. A
                # modal would have to compose its own copy of the agent
                # list to offer the same thing, which is two independent
                # writers of one piece of display state -- the bug shape
                # this project has already found and fixed once.
                #
                # BOTH panes stay mounted; only `current` changes. That
                # is what lets a running turn go on writing to the live
                # transcript while you read something else, with no
                # buffering and nothing to flush on the way back. A hidden
                # pane measures 0, so each one writes at the width of the
                # pane on screen (`Transcript._region_width`) -- or what
                # the turn wrote behind the viewer came back wrapped at 78.
                with ContentSwitcher(initial="transcript", id="pane"):
                    yield Transcript(id="transcript")
                    yield Transcript(id="thread-view")
                    # ROADMAP_v3 §49 (SS14). A third child of the same
                    # switcher: a session is read the way a stored run
                    # is, so it belongs beside it rather than in a
                    # modal that would hide the sidebar saying what
                    # else is running.
                    yield Transcript(id="session-view")
                    # ROADMAP_v3 §55 (TR10). A FOURTH child, and the
                    # reason is not the one the third had. `#session-view`
                    # exists separately because the thread poll would
                    # wipe anything drawn into `#thread-view`; this view
                    # is never polled, so that argument does not apply.
                    # What applies is that a pane named for sessions
                    # holding a tool call is a name that lies, and
                    # `close_thread_view` resetting every pane stays a
                    # statement rather than a hope.
                    yield Transcript(id="call-view")
                # §38. Between the transcript and the prompt, so the
                # collapsed thinking line reads as the bottom of the
                # conversation. Hidden until a span starts, TodoPanel-style,
                # so it costs no rows when show_thinking is on.
                yield ThinkingIndicator(animations=self._animations,
                                        id="thinking-indicator")
                if self._todo_position == "bottom":
                    yield TodoPanel(id="todo-panel")
                # Batch 55. LAST before the prompt, and that is the whole
                # placement: #prompt is dock: bottom, so the last widget in
                # the flow lands directly above it and the panel opens
                # upwards without a layer, an offset or a screen. Hidden
                # until a slash is typed, ThinkingIndicator-style.
                yield SlashSuggest(id="slash-suggest")
                # Batch 54. Wraps and grows to four rows as it is typed,
                # then collapses on submit -- see PromptInput for why this
                # is a TextArea and what `priority=True` buys on enter.
                yield PromptInput(placeholder="Message, or /help", id="prompt")
            with Vertical(id="sidebar"):
                yield RavenPanel(animations=self._animations,
                                 still_when_idle=hosted.is_hosted(),
                                 id="raven")
                yield EffortRaven(id="effort-raven")
                # ROADMAP_v3 §141 (CP7). The preset, directly above the
                # posture badge it so often explains, and hidden for the
                # shipped default the way that badge is.
                yield PresetBadge(presets.badge_lines(), id="preset-badge")
                # §40. Above the ravens' siblings and always in view: a
                # posture is not a transient, so it does not belong in the
                # transcript where it would scroll away.
                yield PostureBadge(posture.current().unsafe_reasons(),
                                   id="posture-badge")
                # ROADMAP_v3 §149 (ST8, ST24). Where SSH commands go, under
                # the badge that says the backend is on, and redrawn by /ssh
                # (`refresh_ssh_line`). Hidden while the backend is off.
                yield SshTargetLine(_ssh_target_label(), id="ssh-target-line")
                # Batch 59. Under the posture badge, which §40 put above
                # the ravens' siblings and wants kept in view; above the
                # usage line, so "who is working" sits with the ravens
                # rather than among the figures. Hidden until there is an
                # agent or a spawn, PostureBadge-style.
                yield AgentPanel(id="agent-panel")
                # ROADMAP_v3 §49 (SS14). Directly under the agent
                # panel, because the two answer one question between
                # them -- who is working, and what is running for
                # them -- and a session almost always belongs to the
                # run named above it. Hidden until something is live,
                # AgentPanel-style.
                yield SessionPanel(id="session-panel")
                # #4: billed-since-resume and current context size, one
                # line. Hidden until a turn produces figures.
                yield UsageLine(id="usage-line")
                # ROADMAP_v3 §53: the network meters, under the figures
                # they read with. Hidden while every meter is off.
                yield NetworkLine(id="network-line")
                if self._todo_position not in ("top", "bottom"):
                    yield TodoPanel(id="todo-panel")
                yield ResearchProgress(id="research-progress")
        yield Footer()

    def on_mount(self) -> None:
        # HELD BEFORE THE LOG HANDLER IS ATTACHED, because the handler is
        # the fastest way to need it: the first routed WARNING can arrive
        # from any thread at any moment, including one where a modal is
        # on top. See the `_transcript` property for why holding it is
        # what makes that survivable.
        self._transcript_widget = self.query_one("#transcript", Transcript)
        self._usage_widget = self.query_one("#usage-line", UsageLine)
        self._network_widget = self.query_one("#network-line", NetworkLine)
        self._raven_widget = self.query_one("#raven", RavenPanel)
        self._goal_widget = self.query_one("#goal-banner", GoalBanner)
        self._todo_widget = self.query_one("#todo-panel", TodoPanel)
        self._progress_widget = self.query_one(
            "#research-progress", ResearchProgress)
        self._thread_view_widget = self.query_one("#thread-view", Transcript)
        self._session_view_widget = self.query_one(
            "#session-view", Transcript)
        self._call_view_widget = self.query_one("#call-view", Transcript)
        self._crumb_widget = self.query_one("#thread-crumb", ThreadCrumb)
        self._pane_widget = self.query_one("#pane", ContentSwitcher)
        self._session_panel_widget = self.query_one(
            "#session-panel", SessionPanel)
        # §49 (SS14). Registered here rather than at construction
        # because the first thing the sink does is post, and a
        # message posted before the widgets exist is a message
        # whose handler queries a panel that is not there yet.
        shell_sessions.sessions.set_sink(self._session_sink)
        # What is already running, for a shell that mounted while
        # sessions were live -- the sink only speaks on a CHANGE,
        # so without this the panel would stay blank until the
        # next one moved.
        self.refresh_session_panel(shell_sessions.sessions.rows())
        # Attached before anything else can log. Removed in on_unmount --
        # the handler holds a reference to this app, so leaving it on the
        # root logger would keep a dead app alive and, in the test suite,
        # stack one handler per App instance.
        self._log_handler = TranscriptLogHandler(self)
        logging.getLogger().addHandler(self._log_handler)

        themes.register_all(self)
        # AFTER register_all: _startup_theme consults available_themes,
        # which is empty of this project's fourteen until they are
        # registered. The flag arms AFTER the assignment, so mounting is
        # not itself a selection.
        self._theme_name = self._startup_theme()
        self.theme = self._theme_name
        self._theme_persisting = True
        self.query_one("#effort-raven", EffortRaven).effort = self.effort
        self.refresh_goal_banner()
        self.refresh_todo_panel()
        self.refresh_agent_panel()
        self.refresh_status()
        # A meter already full from an earlier session shows at once.
        self.refresh_network_line(force=True)
        # §79. A hosted session's screen goes to a browser over the
        # network, and a blinking cursor is two redraws a second to a tab
        # nobody is typing in (RavenPanel's `still_when_idle` says what that
        # costs and what else it broke). Measured in batch 168.
        if hosted.is_hosted():
            self.query_one("#prompt", PromptInput).cursor_blink = False
        # Batch 61. HERE and not in __init__: "up" means the shell
        # has been on screen, not that an object was constructed.
        self._meter.begin_session(monotonic())
        if self._animations:
            # RavenPanel's cadence, spelled once and imported. Created
            # PAUSED (ThinkingIndicator's shape) and resumed only while
            # a turn runs -- `tui.animations: false` therefore costs
            # exactly the two silences a token delta cannot cover: a
            # long tool call, and pre-first-token latency.
            self._meter_timer = self.set_interval(
                ANIMATION_INTERVAL, self._refresh_meter, pause=True)
        self._refresh_meter()
        # ROADMAP_v3 §101 (LF2). --thread opens that conversation through
        # the path /resume uses, guards and all; an id that cannot be
        # opened is switch_to_thread's own transcript error, and the
        # session goes on with a fresh thread. ABOVE the banner, for two
        # reasons: the replayed history reads first and this launch's own
        # lines follow it, and the switch CLEARS the transcript, which is
        # empty only until the banner. A line logged during the mount is
        # not on it yet -- TranscriptLogHandler posts a message, handled
        # after on_mount returns -- so the clear cannot take one.
        if self._launch_thread is not None:
            self.switch_to_thread(self._launch_thread)
        self._write_session_banner()
        # #138. Beside the status line it qualifies, before anything the
        # user might type. write_error, matching /model: an unknown
        # provider or a missing key is the same fact at both moments.
        for warning in self._startup_warnings:
            self._transcript.write_error(warning)
        for line in _hosted_banner():
            # Batch 199: the star line in its own role, coloured and with
            # its address armed; the rest is the harness narrating.
            if line == _STAR_LINE:
                self._transcript.write_role("invite", line)
            else:
                self._transcript.write_system(line)
        # Batch 121. Beside batch 87's for the same reason, and ABOVE it
        # because these are facts about this launch rather than about the
        # install: "I created your user-level mcp.json" is the first thing
        # to read if you are about to go looking for it.
        for line in self._startup_notices:
            self._transcript.write_system(line)
        # Batch 87. Same rule, one batch later and a different source: an
        # `npm update` replaces config.yaml, config_update.py merges the
        # user's values back in and PRINTS what it kept and dropped -- to a
        # stdout this screen is about to erase. The file it also leaves is
        # what survives that, and this is where a person reads it.
        for line in config_update.unseen_report():
            self._transcript.write_system(line)
        config_update.mark_report_seen()
        self._transcript.write_system("Type /help for commands.")
        prompt = self.query_one("#prompt", PromptInput)
        # Batch 55. Handed over once, here, rather than looked up per
        # keystroke: app.py stays the thing that introduces two widgets to
        # each other, and a PromptInput built bare (which the suite does)
        # keeps `suggest = None` and behaves exactly as it did in batch 54.
        prompt.suggest = self.query_one("#slash-suggest", SlashSuggest)
        self._mention_index = FileIndex(config_loader.get_project_path())
        self._mention_scan_running = False
        prompt.file_completion = self._file_completion
        self._refresh_mention_index()
        self.set_interval(0.25, self._refresh_mention_index)
        prompt.focus()
        if self.effort and self._effort_named:
            # A persisted effort level was trusted as-is and sent on every
            # turn, unlike the sibling tui.theme three lines up which gets
            # themes.resolve()'s fallback. A stale or mistyped level meant
            # every turn failed with a provider 400 until the user
            # happened to run /effort auto. Verified off the UI thread,
            # so a slow or unreachable Models API delays the check, not
            # the app. Gated on _effort_named: see its comment in
            # __init__ for why a default-derived level does not probe.
            self.start_effort_lookup(None, validate_only=True)
        if self._launch_refs:
            # §101, --ref: the same writer /ref uses, on a worker, because
            # each reference is a summarising model call.
            attach_launch_refs(self, self._launch_refs)
        if self._launch_setup:
            # ROADMAP_v4 §178. Over a finished app, so closing it leaves
            # exactly what a launch without it shows.
            self.call_after_refresh(_setup_open, self, self._launch_setup)

    def _startup_theme(self) -> str:
        """The theme to mount on: the last one selected, unless
        settings.json has changed its mind since.

        Three fallbacks to the configured theme, and the third is the one
        that is easy to miss. App.theme VALIDATES against
        available_themes and raises InvalidThemeError on a name it does
        not know (verified against the installed textual, per D22), so
        a store written by a build with a theme this one has retired --
        or by a future build with more of them -- would be a crash at
        mount rather than a preference nobody could honour. themes.resolve
        cannot cover it: its whitelist is this project's fourteen, and a
        theme picked from ctrl+p's palette is one of Textual's own.

        The staleness rule is the second branch. A remembered choice
        outranks settings.json only while tui.theme still says what it
        said when the choice was made; edit it (or add it, or remove it)
        and the file re-asserts itself. Same shape as workspace_trust's
        content hash and the MCP store's entry digest -- an edited config
        is re-read rather than silently outranked forever, which is the
        alternative that would make editing tui.theme a silent no-op.
        """
        remembered = preferences.load_theme()
        if remembered is None:
            return themes.resolve(self._settings_theme)
        if remembered["settings_theme"] != self._settings_theme:
            return themes.resolve(self._settings_theme)
        if remembered["theme"] not in self.available_themes:
            return themes.resolve(self._settings_theme)
        return remembered["theme"]

    def _startup_model(self) -> tuple[str, str]:
        """The pair to mount on: the last one chosen with /model, unless
        something better-informed has spoken since (§43, RM3).

        _startup_theme's shape, one preference along, and for the same
        reason batch 36 gave: the rule that nothing writes to
        settings.json is about that FILE -- a project's copy beats the
        user's (D29) and it is hand-authored -- not about whether a
        choice may be remembered. Writing default_model into it would be
        worse than merely rude here: the project copy lives inside D17's
        trust content hash, so a session rewriting it would re-trigger
        the trust prompt at the next launch.

        Four fallbacks to the resolved pair, and the first is this
        preference's own:

          - a --provider/--model flag named the pair for this launch. It
            is an instruction about now, and it outranks a memory of
            then;
          - nothing is remembered;
          - the staleness key differs, i.e. default_provider or
            default_model in settings.json no longer says what it said
            when the choice was made. Edit either, add either, or remove
            either and the file re-asserts itself -- which is why the
            recorded values are the RAW ones and None stays
            distinguishable from a string;
          - the remembered provider is no longer configured. That is
            /model's own unknown-provider refusal applied at mount:
            api_initialization would raise on the first turn instead, a
            long way from the providers.json edit that caused it.
            load_provider_data() returns {} for a missing file, so a
            fresh clone takes this branch rather than failing.

        The pair is restored WHOLE or not at all. A model name is
        meaningless against the wrong provider, so mixing a remembered
        model with a configured provider would be a configuration nobody
        chose.
        """
        if self._cli_pinned:
            return self.provider_name, self.model
        remembered = preferences.load_model()
        if remembered is None:
            return self.provider_name, self.model
        if (remembered["settings_provider"] != self._settings.get("default_provider")
                or remembered["settings_model"] != self._settings.get("default_model")):
            return self.provider_name, self.model
        import credentials

        if remembered["provider"] not in credentials.load_provider_data():
            logger.warning(
                "Remembered provider %r is not in %s; starting on %s | %s "
                "instead.", remembered["provider"], credentials.location(),
                self.provider_name, self.model)
            return self.provider_name, self.model
        self._model_restored = True
        return remembered["provider"], remembered["model"]

    def watch_theme(self, theme: str) -> None:
        """Remember every theme change, whatever route made it.

        Textual's reactive machinery calls _watch_theme (its own restyle)
        and THEN a subclass's watch_theme, so this covers /theme and
        ctrl+p's command palette alike -- the palette is enabled here and
        offers Textual's built-ins beside this project's fourteen, and a
        selection it made that vanished at the next launch would be
        exactly the silent no-op this feature exists to remove. Hooking
        _cmd_theme instead would have missed it.

        One parameter, so Textual passes the NEW value (invoke_watcher
        dispatches on parameter count). Nothing is written before
        on_mount arms the flag: App.theme is a Reactive with init on, so
        without that guard every launch would record the theme it merely
        restored, and a default would become indistinguishable from a
        choice.
        """
        if not self._theme_persisting:
            return
        self._theme_remembered = preferences.remember_theme(
            theme, self._settings_theme)

    def on_unmount(self) -> None:
        # BATCH 145. The release used to live only in `exit()`,
        # which is every DELIBERATE route out and not the involuntary one:
        # textual's `_handle_exception` goes to `_fatal_error()` ->
        # `_close_messages_no_wait()` and never calls `App.exit()`. So an
        # unhandled UI error tore the app down with a worker still parked
        # in `channel.get(timeout=ATTENDED_APPROVAL_TIMEOUT_S)` -- 600s as
        # shipped, on a NON-daemon executor thread that holds `App.run()`,
        # which presents as a hang rather than an error.
        #
        # Measured, against a real App subclass mirroring this exit funnel:
        # a deliberate quit reached exit() and this handler; an unhandled
        # exception reached ONLY this handler. So this is the funnel both
        # paths share, which is the property `exit()` was chosen for and
        # does not have.
        #
        # `exit()` keeps its own copy of these two lines. The release
        # reads-and-clears, so it is idempotent, and setting the flag
        # twice costs nothing -- while removing it from `exit()` would
        # make the window between a quit and the unmount a window with no
        # flag set, which is precisely what the seven `ask_*_blocking`
        # guards are for.
        self._shutting_down = True
        self._release_permission_channel()
        self.stop_connect_wait()
        handler = getattr(self, "_log_handler", None)
        if handler is not None:
            logging.getLogger().removeHandler(handler)
            self._log_handler = None
        # §49 (SS14), beside the log handler and for its reason:
        # both are process-wide registrations this app made, and
        # one left behind outlives the widgets it posts to.
        if shell_sessions.sessions.sink is self._session_sink:
            shell_sessions.sessions.set_sink(None)

    def on_log_record_message(self, message: LogRecordMessage) -> None:
        """Render a routed log record in the role the handler chose.

        Never re-enters the logger: Transcript.write* does no logging, so
        a handler feeding a widget that logs cannot loop here.

        `write_role("error", ...)` is byte-identical to `write_error()` --
        both flush the stream and fall to _render_entry's else branch --
        so routing both levels through one call costs the error path
        nothing and gives the warning path the style it never had.
        """
        self._transcript.write_role(message.role, message.text)

    def _write_session_banner(self) -> None:
        """What this session is configured as, as one line (§43, RM2).

        Written at mount and again by /new, which redraws the window --
        so a thread started after a /model switch says which pair it is
        actually on rather than the one the app launched with. One
        helper because two copies of a status line are two copies that
        can disagree, which is the shape §26 spent a decision removing
        from the trace.

        "(remembered)" marks a pair restored from the preference store
        rather than resolved from settings.json or config.yaml (§43, RM3).
        #138's rule: a launch should not have to be guessed at, and a
        session silently coming up on a model no config file names is
        exactly the confusion this feature would otherwise trade for the
        one it fixes. It is the counterpart of /theme's "Remembered for
        the next launch."
        """
        remembered = " (remembered)" if self._model_restored else ""
        pair = (self._unconnected_hint()
                or f"{self.provider_name} | {self.model}{remembered}")
        self._transcript.write_system(f"{pair} | theme {self._theme_name}")
        # ROADMAP_v3 §57 (SM10), and #138's rule above once more: spawned
        # subagents coming up on a model no config file names must not have
        # to be guessed at either. The submodel is only ever remembered.
        sub = model_connect.submodel_label()
        if sub:
            self._transcript.write_system(
                f"Subagents: {sub} (remembered; /submodel off clears it)")
        second = model_connect.fallback_line()
        if second:
            self._transcript.write_system(second)

    # -- the turn meter (batch 61) ------------------------------------------

    @property
    def _busy(self) -> bool:
        return self._busy_state

    @_busy.setter
    def _busy(self, value) -> None:
        """The one funnel a turn clock can hang off.

        A PROPERTY rather than a rename, and the arithmetic is the
        argument: `_busy` is written at eleven sites with four distinct
        turn exits (on_turn_finished, on_one_shot_finished,
        on_research_finished, and _cmd_compact's worker `finally` via
        call_from_thread), and read by 89 references across 11 test
        files. A clock started at one of those and stopped at another
        WILL leak -- that is the defect batch 60 removed from
        core/loop.py, one layer up. Batch 54 made the same trade for
        the same reason: a one-line property is cheaper than sixty
        edits made to land a rendering change.

        Guarded like Transcript._styles: this runs during __init__ and
        in bare-built apps across the suite, where there is no screen
        to query and no timer to move.
        """
        value = bool(value)
        was = self._busy_state
        self._busy_state = value
        if self._meter is None:
            # A bare-built app (see the class defaults above): the flag
            # is the whole contract there.
            return
        if value == was:
            # Idempotent. `_busy = True` is assigned twice on at least
            # one path, and the second must not restart the clock.
            return
        if not value and self._pending_restart is not None:
            # Batch 84. A turn just ended and a `/config` write is waiting
            # on it. Deferred to the message pump rather than exiting from
            # inside this setter: the assignment happens in the middle of
            # on_turn_finished, which still has a transcript to write and a
            # meter to stop after it returns. Below the bare-app guard for
            # the same reason everything else here is -- an app with no
            # screen has no pump to defer onto.
            self.call_after_refresh(self._fire_pending_restart)
        now = monotonic()
        if value:
            self._meter.start(now)
            # §97 (UF1). Summed per terminal response since this batch, so
            # it starts at the turn: a count left by a turn whose line was
            # never written must not join the next one's.
            self._turn_output_tokens = None
        else:
            # Read BEFORE stop, which closes the turn and zeroes it.
            self._last_turn_generating = self._meter.generating(now)
            self._last_turn_elapsed = self._meter.stop(now)
        self._sync_meter_timer()
        self._refresh_meter()

    # -- what is occupying the shell (ROADMAP_v3 §49, SS2) ------------------

    @property
    def _session_thread(self):
        """The thread the session manager knows this shell by, or None.

        `_memory`, NEVER `memory`: the public property constructs a
        ConversationMemory and writes a ConversationThread row on first
        touch, and asking "is anything running?" must not be what creates
        a conversation. A shell with no thread yet owns no sessions, which
        is what None means to every caller here.
        """
        return getattr(self._memory, "thread_id", None)

    def refuse_if_occupied(self, action: str, *, by_sessions: bool = True
                           ) -> bool:
        """Whether `action` must be refused right now, saying why.

        `by_sessions=False` is a plain MESSAGE's question since batch 265
        (SS2 as amended, the owner's choice): live sessions do not hold a
        message back, only a running turn does. A message sent while the
        wait is between replies never reaches this -- `_hand_to_wait`
        takes it first -- so what this still refuses for one is a turn
        actually running, a wake turn included, with the words any turn
        gets.

        SS2 gives the shell a SECOND way to be occupied. Before this, one
        condition (`_busy`) was checked at eight sites with the same three
        lines copied between them; live background sessions add a
        condition that blocks the same set of actions for a different
        reason and with a different remedy. Eight sites growing a second
        clause each is how the two halves of one question drift apart --
        the ratchet G3 removed, reached from the other side -- so the
        question is asked in one place and the sites ask it.

        SESSIONS FIRST, because that message is the actionable one. While
        the wake loop runs, `_busy` is True *because* sessions are live, so
        "Still working" would be true and useless: it names no way out.
        The session message names the key that ends the wait. Once nothing
        is live, `_busy` answers for an ordinary turn as it always did.

        Deliberately NOT a gate on the prompt widget. The box stays
        editable (`_set_prompt_enabled` is the viewer's affordance, not
        this one) because the commands SS2 keeps usable -- `/kill`, quit --
        are typed into it.
        """
        thread_id = self._session_thread
        if by_sessions and thread_id is not None \
                and shell_sessions.sessions.blocks(thread_id):
            # `waited_on`, not `live_for` (batch 265): an interactive
            # shell does not hold the shell (SS25), so it is not one of
            # the sessions this sentence asks the user to wait for.
            live = shell_sessions.sessions.waited_on(thread_id)
            plural = "" if live == 1 else "s"
            self._transcript.write_error(
                f"{live} background session{plural} still running — "
                f"{action} once they finish, or press ctrl+b to stop them.")
            return True
        if self._busy:
            self._transcript.write_error(
                "Still working — wait for this turn to finish.")
            return True
        return False

    def _hand_to_wait(self, text: str) -> bool:
        """Take a message sent while the session wait is between replies
        (ROADMAP_v3 §49, SS2 as amended in batch 265). Whether it was taken.

        TAKEN means it will run: the worker sees it, leaves the wait with
        the sessions still running, and `on_turn_finished` starts its turn
        -- a turn of its own, with its own clock, escape and held results,
        because that is what the owner asked for and because it IS a user
        turn. The results that land meanwhile wake after it (`put_back`,
        and the wait its own turn ends in).

        NOT taken while a wake turn runs, or once one message is already
        waiting: the owner's choice is that a send then is refused as it
        is during any turn, and the caller asks the funnel for the words.

        UNDER `_wait_lock`, beside the worker's own read of it: the phase
        is what this decides on, and the worker decides to start a wake on
        the strength of what this writes. The nudge is outside the lock.
        The order, wherever both are held, is `_wait_lock` and then the
        manager's (the worker's `put_back`); `wait_for_wake` reads
        `_handed_message` under the manager's alone, with no lock of ours.
        """
        with self._wait_lock:
            if self._wait_phase != _WAIT_IDLE or \
                    self._handed_message is not None:
                return False
            self._handed_message = text
        shell_sessions.sessions.nudge()
        return True

    def _message_is_waiting(self) -> bool:
        """`wait_for_wake`'s stop: a plain attribute read, because it is
        called under the manager's lock."""
        return self._handed_message is not None

    def _take_handed_message(self):
        with self._wait_lock:
            text, self._handed_message = self._handed_message, None
        return text

    def _sync_meter_timer(self) -> None:
        """Tick only while a turn is running (ThinkingIndicator's rule).

        A 0.4s tick against an idle shell is exactly the redraw loop
        RavenPanel.pause_animation exists to avoid. The price, named
        rather than discovered: uptime is refreshed at every turn
        boundary and on every loop event, so a session left idle shows
        the uptime it had when the last turn ended until the next one
        starts."""
        if self._meter_timer is None:
            return
        if self._busy_state:
            self._meter_timer.resume()
        else:
            self._meter_timer.pause()

    def _model_wait_text(self) -> str:
        """What this turn is waiting on the model for, or "" (ROADMAP_v3
        §102, MW3): `waiting 4m12s` before a call's first byte, `last byte
        14s` once its stream has gone quiet. Read from the conversation's
        live record, which the loop keeps phase-only.

        ONLY WHILE THE METER TICKS. With `tui.animations: false` nothing
        repaints the border between events, so a `waiting 0s` drawn as a
        call went out would stand there for as long as the call was
        silent -- a figure that is wrong, which is worse than none.
        """
        if self._meter_timer is None or not self._meter.running:
            return ""
        # `_memory`, NEVER `memory`: the property BUILDS the thread on
        # first use, and a border repaint is not a use. Measured, the
        # suite's storage-failure test died here when it went through the
        # property: the repaint at `_busy = True` precedes the turn's own
        # first touch of the thread.
        thread_id = getattr(getattr(self, "_memory", None), "thread_id", None)
        return live_runs.model_wait(live_runs.runs.read(thread_id))

    def _refresh_meter(self) -> None:
        """Paint the live figures onto the prompt's bottom border.

        THE BORDER SUBTITLE, which costs zero rows -- and #prompt's
        border TITLE is already taken by the TextArea placeholder,
        which a TextArea has no other way to carry. RichLog cannot
        rewrite a drawn row, so the live half could never have lived
        in the transcript; this is the nearest surface to the input
        box that redraws.

        EVENT-DRIVEN FIRST, timed second. on_loop_event_message calls
        this once per token delta, and those keep arriving while the
        commit cap withholds a table -- it is the renderer that is
        holding, not the stream -- so the figures stay live through
        the silence whether or not the timer is running. The
        change-guard is what makes that nearly free (UsageLine's
        shape): a repaint happens only when the rendered string is
        actually different.

        The modal pause is read off the SCREEN STACK rather than
        hooked into the four push_screen sites, so every modal counts
        including ones added after this batch. Measured: textual's
        on_screen_suspend does not reach the App, but the stack depth
        moves 1 -> 2 -> 1 reliably.
        """
        if self._meter is None:
            return
        now = monotonic()
        try:
            blocked = len(self.screen_stack) > 1
        except Exception:  # noqa: BLE001 -- no screen yet; nothing is blocking
            blocked = False
        self._meter.set_blocked(blocked, now)
        text = self._meter.subtitle(now, self._model_wait_text())
        if text == self._meter_last:
            return
        self._meter_last = text
        try:
            self.query_one('#prompt', PromptInput).border_subtitle = text or ''
        except Exception:  # noqa: BLE001 -- unmounted; nothing to paint
            pass

    def _write_turn_time(self) -> None:
        """Say the turn is over, under the answer it belongs to.

        `system` -- the harness talking about itself -- which is
        already in META_ROLES, so /copy conversation keeps excluding
        it. A new role would have to be classified in both role sets,
        and tests/test_themes.py holds both halves against
        MESSAGE_ROLES.

        The exact token count is the provider's own, and where a
        provider reports none NO TOKEN CLAIM IS MADE -- a zero would
        say the model wrote nothing on twelve of the fifteen
        configured providers (D21: OpenAI-compatible streaming reports
        no usage unless stream_options is sent, which Mistral rejects
        outright)."""
        if self._meter is None:
            return
        elapsed = self._last_turn_elapsed
        self._last_turn_elapsed = None
        if elapsed is None:
            # `_busy` was cleared without a turn having run.
            return
        generating = self._last_turn_generating
        self._last_turn_generating = None
        self._transcript.write_role(
            'system',
            self._meter.completion(elapsed, self._turn_output_tokens,
                                   generating))
        self._turn_output_tokens = None

    def refresh_ssh_line(self) -> None:
        """Redraw the sidebar's SSH line after `/ssh` changed the targets
        (ROADMAP_v3 §149, ST24): the badge above it is drawn once, for a
        posture frozen at launch, and the target is not."""
        try:
            line = self.query_one("#ssh-target-line", SshTargetLine)
        except NoMatches:
            return
        line.show(_ssh_target_label())

    def refresh_status(self) -> None:
        """Keep the header showing which provider/model turns will use.

        The mount banner scrolls away, so after a /model switch there was
        nothing on screen saying what the next turn would actually call --
        and getting that wrong is the difference between a working turn
        and an auth error.

        §79: until a hosted session holds a key for the pair, it says what
        to type instead (`_unconnected_hint`).

        ROADMAP_v3 §83 (CG8, CG19): on the ChatGPT plan the line says so,
        in OpenAI's words, and `format_title` adds the Manage usage click.

        ROADMAP_v3 §57 (SM10): while a submodel is set the line ends with
        `· subagents: PROVIDER | model`, and says nothing about it
        otherwise. LAST, after the plan's words, so those keep describing
        the pair they follow; `format_title` puts Manage usage back beside
        them.
        """
        pair = f"{self.provider_name} | {self.model}"
        if self.provider_name == "CHATGPT":
            from core import chatgpt_auth

            state = chatgpt_auth.status()
            # §137 (MA3, the owner's choice): whose plan, by its email.
            who = f" | {state.email}" if state.email else ""
            if not state.signed_in:
                pair += " | Signed out | use /connect or add API key"
            elif not state.plan_usage:
                pair += (f"{who} | Plan access not granted | use /connect or "
                         f"add API key")
            else:
                pair += f"{who} | {_USING_PLAN}"
        sub = model_connect.submodel_label()
        if sub:
            pair += f"{_SUBAGENTS_SEPARATOR}{sub}"
        self.sub_title = self._unconnected_hint() or pair

    def format_title(self, title: str, sub_title: str) -> Content:
        """Textual's title line, plus Manage usage on the ChatGPT plan
        (ROADMAP_v3 §83, CG19).

        Textual's header cannot hold a URL, so the words carry ONE FIXED
        ACTION, `app.manage_usage`. It is a constant: no model output and no
        provider text reaches the markup, which is the reason the
        transcript's links are style metadata rather than action strings
        (batch 58). Measured headless on Textual 8.2.8: a click on the words
        runs the action and does not toggle the header's tall mode.
        """
        # §57 (SM10): a submodel's words follow the plan's, so the click is
        # placed after the PLAN's words rather than at the end of the line,
        # and the subagents part follows it as plain text.
        head, sep, tail = sub_title.partition(_SUBAGENTS_SEPARATOR)
        if not head.endswith(_USING_PLAN):
            return super().format_title(title, sub_title)
        content = Content.assemble(super().format_title(title, head),
                                   (" · ", "dim"),
                                   Content.from_markup(_MANAGE_USAGE_MARKUP))
        return Content.assemble(content, sep + tail) if sep else content

    def action_manage_usage(self) -> None:
        """Open ChatGPT's usage page (CG8): the header's Manage usage."""
        from core import chatgpt_auth

        self._transcript.open_url(chatgpt_auth.USAGE_URL)

    def _unconnected_hint(self) -> "str | None":
        """What to type, while a hosted session holds no key for the pair
        in use; None once it does, and always in a local install (§79).

        A hosted session starts with nothing connected, so the pair
        config.yaml names is one it holds no key for: the header AND the
        session banner said `ANTHROPIC | claude-sonnet-5` to a visitor who
        could use neither (batch 168; the banner was found on the live
        bridge after the header was fixed). One helper for both, for the
        reason `_write_session_banner` gives.
        """
        if not hosted.is_hosted():
            return None
        connected = model_connect.connected_providers()
        if self.provider_name in connected:
            return None
        return ("no model chosen | type /model" if connected
                else "no model connected | type /connect")

    def start_effort_lookup(self, requested, validate_only=False) -> None:
        """Fetch this model's accepted effort levels in a worker."""
        def work() -> None:
            try:
                client = api_initialization(self.provider_name)
                levels = effort_levels_for_model(
                    client, self.provider_name, self.model)
                self.post_message(
                    EffortLevelsReady(levels, None, requested, validate_only))
            except Exception as e:  # noqa: BLE001 - reported to the user
                self.post_message(
                    EffortLevelsReady(None, e, requested, validate_only))

        self.run_worker(work, thread=True, exit_on_error=False,
                        name="effort-levels")

    def start_embedder_probe(self, provider_name: str, model: str) -> None:
        """Embed one short string, to find out whether this pair works.

        A MEASUREMENT RATHER THAN A TABLE (§45, SQ7). Whether a provider
        has an embeddings endpoint, whether this slug is an embedding
        model rather than a chat one, and whether the key is accepted are
        three questions one call answers -- and the alternative is a
        static capability list that goes stale as providers ship
        endpoints, whose wrong answers surface three passes into a
        research run.
        """
        def work() -> None:
            try:
                from core.client import embed_texts

                result = embed_texts(provider_name, model, ["probe"])
                self.post_message(EmbedderProbeReady(
                    provider_name, model, result.dimension, None))
            except Exception as e:  # noqa: BLE001 - reported to the user
                self.post_message(
                    EmbedderProbeReady(provider_name, model, None, e))

        self.run_worker(work, thread=True, exit_on_error=False,
                        name="embedder-probe")

    def on_embedder_probe_ready(self, message: EmbedderProbeReady) -> None:
        """REMEMBER ONLY WHAT WORKED. A pair stored before the probe
        answers would survive a restart as a setting that fails on every
        research run, which is the shape /model's unknown-provider refusal
        already exists to prevent one door along."""
        from core import pipeline_models

        if message.error is not None:
            self._transcript.write_error(
                f"{message.provider_name} | {message.model} cannot be used "
                f"as an embedder: {message.error}")
            return

        self._transcript.write_system(
            f"Embedder set to {message.provider_name} | {message.model} "
            f"({message.dimension}-dimensional). Source similarity becomes "
            f"a cosine from the next research run.")
        if pipeline_models.remember(
                "embedder", message.provider_name, message.model):
            self._transcript.write_system("Remembered for the next launch.")

    def stop_connect_wait(self) -> bool:
        """End a sign-in that is waiting for approval; True if one was."""
        wait, self._connect_wait = self._connect_wait, None
        if wait is None:
            return False
        wait.set()
        return True

    def on_connect_code_ready(self, message: ConnectCodeReady) -> None:
        minutes = max(1, message.expires_in // 60)
        self._transcript.write_system(
            f"Sign in to Hugging Face: open {message.open_url} and confirm "
            f"the code {message.user_code}. Waiting for your approval (the "
            f"code lasts about {minutes} min; /connect cancel stops "
            f"waiting).")
        self._transcript.open_url(message.open_url)

    def on_connect_finished(self, message: ConnectFinished) -> None:
        self._connect_wait = None
        if message.error is not None:
            self._transcript.write_error(message.error)
            return
        if message.preset.sign_in == "chatgpt":
            _finish_chatgpt(self, message.credential)
            return
        _finish_connect(self, message.preset, message.credential)

    def on_chatgpt_answered(self, message: ChatgptAnswered) -> None:
        _chatgpt_answered(self, message.wait, message.params)

    def on_disconnect_finished(self, message: DisconnectFinished) -> None:
        _finish_disconnect(self, message)

    # -- the bridge's ModelScope sign-ins (HD13); each answer counts only
    # for the sign-in this session is waiting for ---------------------------

    def on_bridge_sign_in_url(self, message: hosted_driver.BridgeSignInUrl) -> None:
        wait = self._connect_wait
        if not isinstance(wait, _BridgeSignIn) or not wait.matches(message.request):
            return
        wait.url = message.url
        self._transcript.write_system(
            f"Sign in to {wait.preset.label}: {message.url} — after you "
            f"approve, the page it returns to shows a code; paste it here. The "
            f"token stays in this session, and you can revoke it at "
            f"{_REVOKE_PAGES[wait.preset.sign_in]}.")
        self._transcript.open_url(message.url)
        _ask_bridge_code(self, wait)

    def on_bridge_credential(self, message: hosted_driver.BridgeCredential) -> None:
        wait = self._connect_wait
        if not isinstance(wait, _BridgeSignIn) or not wait.matches(message.request):
            return
        wait.stop_timer()
        self._connect_wait = None
        _finish_connect(self, wait.preset, message.token)

    def on_bridge_sign_in_failed(self, message: hosted_driver.BridgeSignInFailed) -> None:
        wait = self._connect_wait
        if not isinstance(wait, _BridgeSignIn) or not wait.matches(message.request):
            return
        wait.stop_timer()
        self._transcript.write_error(message.reason)
        if message.retry and wait.url:
            _ask_bridge_code(self, wait)
            return
        self._connect_wait = None

    def on_effort_levels_ready(self, message: EffortLevelsReady) -> None:
        if message.validate_only:
            self._apply_effort_validation(message)
            return
        self._apply_effort_command(message)

    def _apply_effort_validation(self, message: EffortLevelsReady) -> None:
        if message.error is not None:
            # Keep the level rather than silently downgrading a deliberate
            # choice on a transient failure; a genuinely wrong one still
            # fails at the provider, which is the honest outcome.
            self._transcript.write_system(
                f"Could not verify effort {self.effort!r} ({message.error}); "
                "keeping it.")
            return
        if self.effort in message.levels:
            return
        if message.levels:
            detail = f"{self.model} accepts {', '.join(message.levels)}"
        else:
            detail = f"{self.model} exposes no reasoning-effort control"
        # §101: say where the level came from, since a flag is not a
        # persisted setting and the remedy differs (retype the command
        # line, or edit settings.json).
        origin = "--effort" if self._effort_pinned else "Persisted effort"
        self._transcript.write_error(
            f"{origin} {self.effort!r} is not usable: {detail}. "
            "Falling back to auto.")
        self.effort = None
        self._effort_origin = "auto (previous level unsupported by model)"
        self.query_one("#effort-raven", EffortRaven).effort = None

    def _apply_effort_command(self, message: EffortLevelsReady) -> None:
        if message.error is not None:
            self._transcript.write_error(
                f"Could not read effort levels: {message.error}")
            return
        # core.client.effort_choice decides, so the CLI's /effort
        # accepts exactly what this one does (§89).
        effort, line, refused = effort_choice(
            message.levels, message.requested, self.effort, self.model)
        if refused:
            self._transcript.write_error(line)
            return
        self.effort = effort
        if message.requested:
            self._effort_origin = "session /effort"
        self.query_one("#effort-raven", EffortRaven).effort = self.effort
        self._transcript.write_system(line)

    @property
    def memory(self) -> ConversationMemory:
        """The active thread, created on first USE rather than at mount.

        on_mount used to build one immediately, and constructing a
        ConversationMemory persists a ConversationThread row -- so
        launching the TUI, reading /help and quitting left a phantom
        empty thread behind, and the Ctrl+T picker filled with rows
        carrying nothing but an id and a timestamp, indistinguishable
        from real ones. The CLI has always created memory only when a
        turn actually happens.
        """
        if self._memory is None:
            self._memory = ConversationMemory()
        return self._memory

    @memory.setter
    def memory(self, value) -> None:
        # `getattr` on the app too: a test may build one without __init__.
        previous = getattr(getattr(self, "_memory", None), "thread_id", None)
        self._memory = value
        # §97 (UF6). A new or resumed thread counts from zero, as `billed`
        # does below. A worker still running for the thread before keeps
        # the ledger it started with, so a background subagent's late
        # calls land there and never in this one. A memory rebuilt for
        # the SAME thread -- /grill-me's reload -- is not a new span, so
        # its ledger stays; /new (None) always starts one.
        if (value is None or previous is None
                or getattr(value, "thread_id", None) != previous):
            self._usage = usage_view.UsageLedger()
        # #4: per-thread state follows the thread (§27's lesson). A new or
        # resumed thread starts session billing at zero; the line hides
        # until that thread's first turn rather than keeping the previous
        # thread's totals. Pre-mount setter calls have no widget yet.
        try:
            self._usage_line._reset()
        except Exception:  # noqa: BLE001 -- not mounted; nothing to reset
            pass

    def run_worker(self, work, *args, **kwargs):
        """Textual's `run_worker`, with a thread worker counted for /usage.

        ROADMAP_v3 §97 (UF9). Every model run this app makes is a thread
        worker -- a turn and its wakes, /research, /init, /summary, /ref,
        /compact -- and a thread does not inherit its starter's context,
        so the ledger is entered HERE, once, rather than at each call site,
        where the next worker to be added would be the one that forgot.
        Taken when the worker is created, so it is the ledger of the
        thread that was on screen when the work began.
        """
        if kwargs.get("thread") and callable(work):
            ledger, inner = getattr(self, "_usage", None), work

            @functools.wraps(inner)
            def work():
                with usage_view.counting(ledger):
                    return inner()
        return super().run_worker(work, *args, **kwargs)

    def _held_widget(self, attr: str, selector: str, kind):
        """Return the widget held at *attr* from `on_mount`, falling back to
        `query_one(selector, kind)` for an unmounted app."""
        widget = getattr(self, attr)
        return widget if widget is not None else self.query_one(selector, kind)

    @property
    def _goal_banner(self) -> GoalBanner:
        """The objective banner, HELD rather than queried per access.

        Same reason as `_usage_line`: refresh_goal_banner() runs off
        notice events and resume paths, both reachable with a modal on
        top. Nothing ever remounts it; the query remains as the fallback
        for an app that was constructed but never mounted.
        """
        return self._held_widget("_goal_widget", "#goal-banner", GoalBanner)

    @property
    def _todo_panel(self) -> TodoPanel:
        """The checklist, HELD rather than queried per access.

        Same reason as `_goal_banner` beside it: refresh_todo_panel()
        runs off the `todo_changed` notice, which a worker can post
        while a modal is open. Nothing ever remounts it (its slot is
        chosen once at mount); the query remains as the fallback for
        an app that was constructed but never mounted.
        """
        return self._held_widget("_todo_widget", "#todo-panel", TodoPanel)

    def refresh_goal_banner(self) -> None:
        # self._memory, NOT self.memory: reading the banner must not be
        # what creates the thread this property exists to defer.
        goal = self._memory.extra.get("goal") if self._memory else None
        self._goal_banner.goal = goal

    def refresh_todo_panel(self) -> None:
        """Re-read the checklist from thread state and repaint.

        Called from the `todo_changed` notice (§23 AC4: from an event, never
        polled), and on mount/resume so a resumed thread shows the list it
        already had -- §27's lesson that per-thread state must follow the
        thread, or the panel keeps showing the previous one's.

        self._memory, not self.memory, for refresh_goal_banner's reason:
        painting a panel must not be what creates a thread.
        """
        todos = self._memory.extra.get("todos") if self._memory else None
        self._todo_panel.todos = todos

    @property
    def _transcript(self) -> Transcript:
        """The transcript widget, HELD rather than queried per access.

        `query_one` on the app searches the ACTIVE screen, so any pushed
        modal shadows `#transcript` and this raised `NoMatches` (§27).
        That was survivable only where a caller remembered to catch it,
        and the callers who cannot are exactly the ones that fire while a
        modal is up: `on_log_record_message` for any routed WARNING+, the
        startup workers' report handlers, and `_timed_out_ask`, whose
        whole occasion IS an open modal. An exception out of a Textual
        message handler takes the app down, so a diagnostic could kill the
        session it was diagnosing -- which is the failure
        TranscriptLogHandler.emit's own docstring refuses one hop earlier.

        Measured on all three: a `logging.warning` under a `ConfirmScreen`,
        an `EffortLevelsReady` carrying a probe failure, and a timeout
        narration for a screen already dismissed. Each killed the app.

        Nothing ever remounts this widget -- there is no `mount()` or
        `remove()` for it anywhere in the app -- so the reference cannot go
        stale, and `/new` clears it through `reset()` rather than replacing
        it. The query remains as the fallback for an app that was
        constructed but never mounted, which is what most of the suite
        does, so those tests behave exactly as they did.

        The consequence worth naming: a line written while a modal is up
        now LANDS, in the real transcript, and is there when the modal
        closes. The `except NoMatches` guards that used to stand in for
        this dropped it instead -- and for a routed warning, dropping it
        defeats the handler that exists because the TUI detached stderr.
        """
        return self._held_widget(
            "_transcript_widget", "#transcript", Transcript)

    @property
    def _usage_line(self) -> UsageLine:
        """The sidebar usage line, HELD rather than queried per access.

        Same reason as `_transcript` above: on_loop_event_message calls
        refresh_usage_line() on EVERY event, and an event posted before
        its modal is pushed is handled after -- at which point a query
        for anything on the main screen raises NoMatches out of the
        handler and takes the app down. Nothing ever remounts this
        widget, so the reference cannot go stale; the query remains as
        the fallback for an app that was constructed but never mounted.
        """
        return self._held_widget("_usage_widget", "#usage-line", UsageLine)

    # -- §47, the read-only thread view ----------------------------------

    def _stored_run_tree(self, root_id) -> list:
        """Finished runs under `root_id`, oldest-first, depth-indented.

        The picker reads the live stack, which forgets a run the moment
        it ends; storage remembers it through the parent link slice 1
        put in a column -- the same source ctrl+click already resolves
        against, so the two routes cannot offer different histories.
        One query per thread WITH children (child_threads is one query
        per parent, not per spawn line), which is cheap for a modal that
        opens on a keypress and never on the hot path. `seen` guards a
        hand-edited cycle, the crumb's rule for the crumb's reason.
        Live threads are EXCLUDED here: the caller owns the live half
        and this half must never list a run twice however the two
        overlap. Each row carries `live: False`; see the screen for why
        that key exists rather than a second list.
        """
        try:
            root = UUID(str(root_id))
        except (ValueError, AttributeError, TypeError):
            return []
        live = {str(row.thread_id) for row in self._agent_stack
                if row.thread_id is not None}
        live.add(str(root_id))
        found, seen, fringe = [], {str(root_id)}, []
        try:
            fringe = [(child, 1) for child in storage.child_threads(root)]
        except Exception:                                   # noqa: BLE001
            logger.exception("Could not read this thread's spawned runs.")
            return []
        while fringe:
            child, level = fringe.pop(0)
            cid = str(child["id"])
            if cid in seen:
                continue
            seen.add(cid)
            if cid not in live:
                name = child.get("agent_name") or f"subagent {cid[:8]}"
                found.append({"label": name, "level": level,
                              "thread_id": cid, "live": False})
            try:
                grandchildren = storage.child_threads(child["id"])
            except Exception:                               # noqa: BLE001
                logger.exception(
                    "Could not read a spawned run's children.")
                continue
            fringe = [(g, level + 1) for g in grandchildren] + fringe
        return found

    def action_kill_session(self) -> None:
        """ctrl+b: stop a background session (§49, SS2).

        PROCESS-WIDE, not this thread's. SS11 scopes the *tools* to the
        caller's own thread, because an agent has no business naming a
        session it did not start -- but this is the user's kill, and the
        thing blocking their input may be owned by a subagent's thread
        rather than their own (SS9: a subagent with live sessions sleeps
        inside its spawn, and its parent's turn is what stalls). A picker
        that hid those would offer no way out of the block they cause.
        `SessionManager.kill` says the same thing from its side: an
        `owner_thread` of None is the user's kill and may name any
        session.
        """
        rows = shell_sessions.sessions.live_rows()
        if not rows:
            # Reachable despite check_action: the last session can finish
            # between the footer's repaint and the press.
            self._visible_transcript.write_system(
                "Nothing is running in the background.")
            return

        def _stopped(session_id) -> None:
            if session_id:
                self._kill_session(str(session_id))

        self.push_screen(SessionKillScreen(_kill_rows(rows)), _stopped)

    def _kill_session(self, session_id: str) -> None:
        """Stop one session, off the UI thread.

        ON A WORKER, and that is not caution: `SessionManager.kill` waits
        up to `_KILL_SETTLE_S` (15 s) for the process to actually die, so
        killing from the message pump would freeze the shell for as long
        as the thing being killed took to notice.

        Nothing is reported here beyond the request. The kill produces a
        `killed` event like any other, which either wakes the turn that
        started it or is held for the user's next message (SS19) -- and
        the result of what they stopped is worth more than an
        acknowledgement that they stopped it.
        """
        def _work() -> None:
            # ANY_OWNER: the person at the keyboard may stop anything they
            # can see, including a subagent's session in another thread.
            # Said out loud since batch 110, when the same authority was
            # spelled `None` and reached three other call sites by default.
            shell_sessions.sessions.kill(
                session_id, owner_thread=shell_sessions.ANY_OWNER,
                reason=shell_sessions.KILL_USER)

        self._visible_transcript.write_system(f"Stopping {session_id}…")
        self.run_worker(_work, thread=True, exit_on_error=False,
                        name=f"kill-{session_id}")

    def action_pick_agent(self) -> None:
        """ctrl+g: choose a run to read, from the keyboard (§47).

        Live rows are the SAME list the sidebar draws, through the SAME
        ordering (`lineage_rows`) -- which is what keeps the two from
        disagreeing about what is running. Below them, the stored
        descendants the stack has already forgotten: a finished run
        stays openable, so a picker that omitted it lied by omission
        while ctrl+click on the same call opened it. The sidebar keeps
        its narrower contract (who is running); the picker answers the
        wider one (what can I read), and the two differ on purpose.
        This iterated `_agent_stack` raw, so it drew arrival order under
        depth indentation: two peers each spawning a grandchild arrive A,
        B, A's child, B's child, and the picker put A's child under B --
        NA17's own defect, in the surface NA17 did not touch.

        Runs with no thread yet are left out. A row that cannot be
        opened would be a control that does nothing, which is the rule
        the sidebar's unbound rows already follow.

        `self._memory`, not `self.memory`: opening a picker must not be
        what creates a conversation (refresh_agent_panel's rule).
        """
        runs = []
        root = getattr(self._memory, "thread_id", None)
        if root is not None:
            runs.append({
                "label": (self.active_agent.name if self.active_agent
                          else "this conversation"),
                "level": 0, "thread_id": str(root), "live": True})
        for row, level in lineage_rows(self._agent_stack):
            if row.thread_id is not None:
                runs.append({"label": row.name,
                              # `level`, and the key is named for what it
                              # holds: the walk's column, exactly as the
                              # panel indents by it. It was called `depth`
                              # for one batch after it stopped being one
                              # (see `lineage_rows` for the difference),
                              # which is the drift storage.py's `getattr`
                              # comments were repaired for. A row whose
                              # parent has no thread still keeps its own
                              # column, because the column is about lineage
                              # and being openable is not.
                              "level": level,
                              "thread_id": str(row.thread_id), "live": True})
        if root is not None:
            # History the stack has forgotten, from the conversation root
            # rather than the viewed thread: one stable list wherever the
            # key is pressed, and the in-viewer facet needs no second
            # rule. Live first, then stored, each half in lineage order;
            # the stored half skips anything still live, so no run
            # appears twice however the two overlap.
            runs.extend(self._stored_run_tree(root))

        def chosen(thread_id) -> None:
            if thread_id:
                self.open_agent_thread(thread_id)

        self.push_screen(AgentPickerScreen(runs), chosen)

    def on_thread_selected(self, message: ThreadSelected) -> None:
        """A panel row or a crumb segment was clicked."""
        self.open_agent_thread(message.thread_id)

    def on_call_selected(self, message: CallSelected) -> None:
        """A tool line in the transcript was ctrl+clicked (§47, widened
        by §49 SS14 and again by §55 TR7/TR12).

        RESOLVED HERE, at press time, which is the whole reason the
        line carries a call id rather than a thread or a session: it is
        drawn before either exists, and a target baked in at draw time
        would have to be nothing.

        ONE HANDLER, branching on the kind the line carried, rather than
        a message type per kind. What a click does is this app's
        question either way, and the three answers differ only in which
        pane they open.

        A SPAWN WITH NO THREAD NOW FALLS BACK TO ITS CALL (TR12) rather
        than to the sentence that used to end this method. That state is
        real -- a spawn refused for an unknown agent, or a depth limit
        that never made one -- and the call's own `{"error": ...}` result
        is precisely what a reader is asking for when they click it. The
        old refusal said "it was refused" and then showed nothing of the
        refusal. A line carries exactly ONE kind, so without this
        fallback the three tools that open a thread or a session would
        have had no route to their own params and results at all.
        """
        call_id = str(message.call_id)
        if message.kind == OPENS_SESSION:
            self.open_session_call(call_id)
            return
        if message.kind == OPENS_THREAD:
            thread_id = self._spawn_threads.get(call_id)
            if thread_id:
                self.open_agent_thread(thread_id)
                return
        # `OPENS_CALL` lands here, and so does either kind above whose
        # target could not be resolved (TR12). A kind this handler has
        # never heard of lands here too, and that is the right answer for
        # any kind that can be added later rather than an oversight: every
        # call has ITSELF, so there is no fourth kind for which "show the
        # call" is wrong. The constant is deliberately not imported --
        # naming it would read as a branch, and this is the floor.
        self.open_tool_call(call_id)

    def open_agent_thread(self, thread_id) -> None:
        """Show a stored thread, read-only (§47).

        VIEW ONLY, and the prompt is disabled rather than merely
        ignored, so that is visible instead of only true.

        Clicking the row for the conversation you are already in CLOSES
        the viewer rather than opening a second copy of it -- the root
        row and the first crumb segment both mean "back to the main
        agent", and making that one behaviour keeps them from being two
        affordances that look identical and are not.
        """
        try:
            resolved = UUID(str(thread_id))
        except (ValueError, AttributeError, TypeError):
            # Metadata is text and a UUID is the only shape that means
            # anything here. Contained rather than raised: this arrives
            # from a click handler, and an unopenable row must not take
            # the app down.
            logger.warning("Ignoring a click naming %r, which is not a "
                           "thread id.", thread_id)
            return
        if resolved == getattr(self._memory, "thread_id", None):
            self.close_thread_view()
            return

        try:
            entries = replay_entries(resolved)
        except Exception as e:                              # noqa: BLE001
            # THE PANE ON SCREEN. This used to write to `_transcript`
            # unconditionally, reasoning that "the viewer is not open
            # yet" -- true of a click in the live transcript and false of
            # the two routes that arrive while it IS open, a crumb
            # segment and a sidebar row. The reader stays where they
            # were, so the message has to be where they are looking.
            self._visible_transcript.write_error(
                f"Could not open that run: {e}")
            return

        # BEFORE the paint, exactly as `switch_to_thread` does it, and for
        # the same reason: the paint arms this run's own `▸ spawn_subagent`
        # lines and the arming is what a click resolves against. Without
        # it the viewer could descend one level and no further on a
        # RESUMED conversation -- the live span and the live tool result
        # never happened in this process, and `child_threads()` is the
        # only source that survives a restart. Contained in the helper, so
        # a run whose children cannot be read still opens.
        self._learn_spawn_threads(resolved)
        # §108: the thread named, because `_viewing` is set only after
        # the paint and the live step is read by it.
        self._paint_thread_view(entries, thread=resolved)
        self._activate_view(
            resolved, self._thread_chain(resolved), "thread-view")

    def _activate_view(self, viewing, crumb, pane_id: str) -> None:
        """Switch the main switcher onto a read-only viewer pane."""
        self._viewing = viewing
        self._crumb.show(crumb)
        self._pane.current = pane_id
        self._set_prompt_enabled(False)
        self._sync_view_poll()
        self.refresh_bindings()

    def close_thread_view(self) -> None:
        """Back to the live conversation. Idempotent.

        Called by escape, by clicking the row you are already on, and by
        anything that changes which conversation the session is in --
        `/new` and a thread switch both, because a trail pointing into
        the thread you just left is worse than no trail.

        CLOSES WHATEVER IS OPEN since §49 (SS14) -- thread, session or,
        since §55 (TR10), one tool call -- and keeps the name: every
        caller means "put the live conversation back", and a second
        closer per kind would be three places that have to agree about
        the crumb, the prompt and the timer. EVERY pane is reset, not
        the one that was up -- resetting the others costs nothing and
        removes the branch that could get it wrong, which is what makes
        a fourth pane cost one line here rather than a decision.
        """
        if self._viewing is None:
            return
        self._viewing = None
        self._viewed_entries = 0
        self._sync_view_poll()
        self._crumb.show(())
        self._pane.current = "transcript"
        self._thread_view.reset()
        self._session_view.reset()
        self._call_view.reset()
        self._set_prompt_enabled(True)
        self.refresh_bindings()

    # -- sessions (§49, SS14/SS18) -------------------------------------------

    def on_session_selected(self, message: SessionSelected) -> None:
        """A row of the session panel was clicked."""
        self.open_session(str(message.session_id))

    def open_session(self, session_id: str) -> None:
        """Show a session this process holds, read-only (SS14).

        The panel's route, and the only one that starts from a session
        id: the panel draws what the manager holds, so by definition
        this process has the session -- running, or one of the finished
        rows the panel keeps since batch 258, whose output the manager
        still has. A row that aged out of the manager between the draw
        and the click is the one race, and it is answered the way a
        missing thread is -- said, not ignored.
        """
        row = shell_sessions.sessions.row(session_id)
        if row is None:
            self._visible_transcript.write_system(
                f"Session {session_id} is no longer here — it finished and "
                f"aged out. Its result is on the line that started it.")
            return
        if row.kind == shell_sessions.KIND_SUBAGENT and row.child_thread:
            # ROADMAP_v3 §100. A background subagent's view IS its run, and
            # §47 already draws a run: the same viewer its agent-panel row
            # and its `▸ spawn_subagent` line open. A session view would
            # show only the answer, which the wake already carries.
            self.open_agent_thread(row.child_thread)
            return
        self._paint_session_view(row)
        self._activate_view(
            (_VIEW_LIVE, str(session_id)),
            self._session_chain(f"session {session_id}"),
            "session-view")

    def open_session_call(self, call_id: str) -> None:
        """Show the session a tool-call line started (SS14, SS18).

        THE TRANSCRIPT'S ROUTE, and it starts from a CALL id because
        that is all the line has -- the same press-time resolution §47
        does for a spawn, and for the same reason: the line is drawn
        before the session has a result.

        TWO SOURCES, TRIED IN THAT ORDER. A session this process still
        holds is read from the manager, which has its live output. One
        it does not -- aged out past the twenty kept (SS12), or started
        before a restart -- is rebuilt from the archive, which is SS18's
        promise and says so in its own header.

        The thread asked is the one whose transcript was clicked, not
        the live conversation: a session line inside the thread VIEWER
        belongs to the run being read, and asking the live thread for it
        would answer "no such call" with complete confidence.
        """
        session_id = self._session_calls.get(str(call_id))
        if session_id:
            row = shell_sessions.sessions.row(session_id)
            if row is not None:
                self.open_session(session_id)
                return
        thread_id = self._viewing_thread or getattr(
            self._memory, "thread_id", None)
        entries = []
        if thread_id is not None:
            try:
                entries = stored_entries(thread_id, str(call_id))
            except Exception as e:                          # noqa: BLE001
                # THE PANE ON SCREEN, `open_agent_thread`'s rule: this
                # click can come from inside the viewer, where a line
                # written to the live transcript is invisible rather
                # than merely quiet.
                self._visible_transcript.write_error(
                    f"Could not open that session: {e}")
                return
        if not entries:
            # §55 (TR12). The call, rather than the sentence that used to
            # end here. "It was refused" is exactly the case where the
            # call's own result says WHY, and this method had it in the
            # same archive it had just read and declined to show it.
            self.open_tool_call(str(call_id))
            return
        self._paint_session_entries(entries)
        self._activate_view(
            (_VIEW_STORED, str(call_id)),
            self._session_chain("session"),
            "session-view")

    # -- one tool call (§55, TR6-TR15) ---------------------------------------

    def open_tool_call(self, call_id: str) -> None:
        """Show one tool call: the whole command, and what it printed.

        THE ARCHIVE IS THE ONLY SOURCE, and that is TR8 rather than a
        simplification. `memory.add_tool_result` persists the exact
        string the provider was handed, so there is no live copy that
        would be better and no retention to manage -- which is also why
        this view needs no poll and no live/stored split of its own.

        NOT FOUND IS SAID, `open_session_call`'s rule and the last
        resort TR12 leaves standing: every other branch of
        `on_call_selected` now falls back HERE, so this is where a click
        on a call that is not in the thread at all has to stop.

        The thread asked is the one whose transcript was clicked, not
        the live conversation -- a tool line inside the thread VIEWER
        belongs to the run being read, and asking the live thread for it
        would answer "no such call" with complete confidence.
        """
        thread_id = self._viewing_thread or getattr(
            self._memory, "thread_id", None)
        entries = []
        if thread_id is not None:
            try:
                entries = call_entries(thread_id, str(call_id))
            except Exception as e:                          # noqa: BLE001
                # THE PANE ON SCREEN, `open_agent_thread`'s rule.
                self._visible_transcript.write_error(
                    f"Could not open that call: {e}")
                return
        if not entries:
            self._visible_transcript.write_system(
                "That call is not in this conversation's record — there is "
                "nothing stored to show.")
            return
        self._paint_call_entries(entries)
        self._activate_view(
            (_VIEW_CALL, str(call_id)),
            self._session_chain("call"),
            "call-view")

    def _paint_call_entries(self, entries) -> None:
        """Draw `(role, text)` entries into the call pane.

        IT RESETS, `_paint_session_entries`' rule, even though nothing
        repaints this pane: the reset is what makes opening a second
        call show the second call rather than both.
        """
        view = self._call_view
        view.reset()
        for role, text in entries:
            view.write_role(role, text)

    def _session_chain(self, label: str) -> list:
        """The crumb for a session view: where you are, and the way back.

        The live conversation's own segment is armed and this one is
        not, which is ThreadCrumb's existing rule -- the last segment is
        where you already are. Built from the chat thread rather than
        from `_thread_chain`, because a session hangs off the run that
        started it and has no lineage of its own to walk.

        §55 (TR10) PASSES `"call"` AS THE LABEL and keeps the name: a
        tool call hangs off its run in exactly the same way and wants
        exactly the same trail, so a `_call_chain` would have been a
        second copy differing in one string.
        """
        thread_id = self._viewing_thread or getattr(
            self._memory, "thread_id", None)
        chain = (self._thread_chain(thread_id) if thread_id is not None
                 else [("chat", None)])
        return list(chain) + [(label, None)]

    def _paint_session_view(self, row, keep_place: bool = False) -> None:
        """Draw a live session, and remember how much output was drawn.

        The tail and the truncation flag come from the manager's buffer
        in one call, and the redaction is core/session_view.py's -- this
        function reads a buffer and paints, and never sees an
        unredacted command.

        EVERYTHING THE BUFFER HOLDS, not `tail_chars()` of it (A23). The
        cut moved into `live_entries`, below the redaction, because a
        credential straddling this boundary was being offered to the
        redactor as two fragments. The number drawn is unchanged.
        """
        buffer = shell_sessions.sessions.buffer(row.id)
        tail, truncated = (buffer.last() if buffer is not None
                           else ("", False))
        self._paint_session_entries(live_entries(row, tail, truncated),
                                    keep_place=keep_place)
        # THE BUFFER'S OWN COUNT, which is what the poll compares
        # against -- see `_poll_session_view` for why the drawn length
        # is the wrong number.
        self._viewed_entries = row.output_chars

    def _paint_session_entries(self, entries, keep_place: bool = False) -> None:
        """Draw `(role, text)` entries into the session pane.

        IT RESETS, `_paint_thread_view`'s rule: the poll repaints, so
        anything written into this pane by hand does not survive.

        `keep_place` for a repaint of the session already on screen, so a
        reader who scrolled up stays there (ROADMAP_v3 §103 SV4); opening
        a session is a new pane and starts at the bottom.
        """
        view = self._session_view
        with view.keeping_place() if keep_place else nullcontext():
            view.reset()
            for role, text in entries:
                view.write_role(role, text)

    def action_close_thread_view(self) -> None:
        self.close_thread_view()

    def _set_prompt_enabled(self, enabled: bool) -> None:
        """Disable the prompt while a stored thread is on screen.

        Best-effort (#104's rule, which still holds for `#prompt`): this
        is a query, so a modal on top hides it. Focus is given back
        explicitly, because disabling a widget takes it away and a
        reader who pressed escape expects to be able to type.
        """
        try:
            prompt = self.query_one("#prompt", PromptInput)
        except NoMatches:
            return
        prompt.disabled = not enabled
        if enabled:
            prompt.focus()

    def _thread_chain(self, thread_id):
        """[(label, id)] from the conversation down to `thread_id`.

        Walked from the STORED parent link rather than from the order
        things were opened in, which is the whole reason slice 1 put it
        in a column: a trail assembled from navigation history would be
        a record of what the reader did, not of what spawned what.

        `seen` guards a cycle. Depth is bounded by SUBAGENT_MAX_DEPTH in
        practice, but a hand-edited database must not hang the UI, and a
        set is cheaper than trusting a bound this function does not own.
        """
        chain = []
        seen = set()
        current = thread_id
        while current is not None and current not in seen:
            seen.add(current)
            try:
                row = storage.get_thread(current)
            except Exception:                               # noqa: BLE001
                break
            if row is None:
                break
            label = (row.get("agent_name")
                     or ("chat" if row.get("kind") == "chat"
                         else row.get("kind") or "run"))
            chain.append((label, str(current)))
            current = row.get("parent_thread_id")
        chain.reverse()
        return chain

    def _sync_view_poll(self) -> None:
        """Run the re-read timer exactly while what the viewer shows is
        still being written.

        A run's own events are drained internally (§18/D6), so the only
        honest source for "what has it written since" is the archive it
        is writing -- the same store replay reads. Nothing about D6
        changes: this polls a database, it does not tap a stream.

        The timer exists only while the viewed thread is one the sidebar
        says is running, so a finished thread is read once and an idle
        session pays nothing.

        §49 (SS14) PUTS A SECOND SUBJECT ON THE SAME TIMER. A live
        session's output is in memory and nowhere else -- the sink fires
        when a session MOVES (starts, matches, finishes), not when it
        prints, so a background session's view would sit frozen between
        its first line and its last. It polls the buffer instead, under
        this function's own discipline: while the session is live, and
        not one tick afterwards. One timer for both, because the two are
        never open at once -- `_viewing` holds one thing.
        """
        live = {str(row.thread_id) for row in self._agent_stack
                if row.thread_id is not None}
        viewing = self._viewing_thread
        wanted = viewing is not None and str(viewing) in live
        session_id = self._viewing_live_session
        if session_id is not None:
            row = shell_sessions.sessions.row(session_id)
            wanted = row is not None and row.state in shell_sessions.LIVE_STATES
        if wanted and self._view_timer is None:
            self._view_timer = self.set_interval(
                THREAD_VIEW_POLL_S, self._poll_view)
        elif not wanted and self._view_timer is not None:
            self._view_timer.stop()
            self._view_timer = None
            # ROADMAP_v3 §108. ONE LAST READ as the run ends. A run writes
            # its last step and THEN closes its span, and the tick before
            # that close can be up to a second earlier, so the view used to
            # stop one step short -- and, with the step in progress drawn
            # live, on an unfinished copy of the step the archive now has.
            if viewing is not None:
                self._poll_thread_view()

    def _paint_thread_view(self, entries, keep_place: bool = False,
                           thread=None) -> None:
        """Draw a viewed run, and remember how much of it was drawn.

        ONE write path for the two callers -- opening a run and the poll
        that follows it -- because they disagreed on the placeholder and
        the count was read off the wrong thing in both, which is the same
        defect twice. `_paint_entries` decides what a stored thread LOOKS
        like; this decides what the VIEWER shows for one.

        IT RESETS, so anything written into the pane BY HAND does not
        survive a repaint -- `_visible_transcript`'s refusals and errors,
        which is the only thing that writes there outside this function.
        Bounded rather than fixed: the poll only runs while the viewed run
        is live, so a stored run keeps such a line indefinitely, and the
        alternative was writing it to a pane the switcher is hiding. Worth
        knowing before treating this pane as somewhere a message lasts.
        """
        view = self._thread_view
        # ROADMAP_v3 §103 (SV4). The poll's repaint keeps a scrolled-up
        # reader's place; measured before, every new entry in a live run
        # took them to the bottom, because this empties the pane first.
        with view.keeping_place() if keep_place else nullcontext():
            self._repaint_thread_view(view, entries)
            # §108 (PW2). Then the step in progress, from the start.
            self._viewed_live = None
            self._draw_live_step(
                view, thread if thread is not None else self._viewing_thread)
        # WHAT THE ARCHIVE HELD, not what the widget drew. See the poll.
        self._viewed_entries = len(entries)

    def _draw_live_step(self, view, viewing) -> None:
        """Draw what the viewed run's step in progress has streamed since
        the last draw (ROADMAP_v3 §108, PW2).

        THE ARCHIVE HOLDS FINISHED STEPS ONLY, so a pass thinking for ten
        minutes, or a subagent writing its first answer, showed nothing
        here until the call ended. Measured in batch 282: 43,000 characters
        streamed and the view's source held the task alone. The rest comes
        from the run's live record (`core/live_runs.py`), in memory and
        written by the loop, and is APPENDED through the transcript's own
        streaming path -- the cost the proposal measured at 0.47 ms of CPU
        per token, where a rewrite costs twice that and grows.

        Thinking first, then text, each where the last draw stopped;
        thinking is skipped with `/thinking` off, as the archive's own is.
        A step that has moved on since the last draw -- persisted,
        retracted, or a new attempt -- is left to the poll, which repaints
        from the archive and draws the new one from its start.
        """
        if viewing is None:
            return
        drawn = self._viewed_live
        snap = live_runs.runs.read(
            viewing,
            text_from=drawn[1] if drawn else 0,
            thinking_from=drawn[2] if drawn else 0)
        if snap is None or not snap.live:
            return
        if drawn is not None and drawn[0] != snap.step:
            return
        if drawn is None and (snap.text_start or snap.thinking_start):
            dropped = max(snap.text_start, snap.thinking_start)
            view.write_system(
                f"[{dropped:,} earlier characters of this step are not kept "
                f"here; the whole step is read back once it ends]")
        if snap.thinking and self._show_thinking:
            view.thinking_delta(snap.thinking)
        if snap.text:
            view.stream_delta(snap.text)
        self._viewed_live = (snap.step, snap.text_total, snap.thinking_total)

    def _repaint_thread_view(self, view, entries) -> None:
        """`_paint_thread_view`'s drawing, which may be fenced by
        `keeping_place`."""
        view.reset()
        # This runs while the switcher is still showing `#transcript`, so
        # the viewer measures 0 -- and paints at the live pane's width by
        # itself, since a hidden pane borrows the on-screen one's. Nothing
        # is handed over and nothing needs clearing: see
        # `Transcript._region_width`.
        self._paint_entries(view, entries)
        if not entries:
            # A run that has not written anything yet -- which is the
            # ordinary state for the first instant of a live one. NOT a run
            # that failed at its first call, whatever this comment used to
            # say: its task message is already one entry, so it never
            # reaches here -- since batch 91 its replay ends with the
            # failure instead. Re-said on every repaint, not only on the
            # first: the poll used to repaint without it and leave the pane
            # blank.
            view.write_system("This run has not written anything yet.")

    def _poll_view(self) -> None:
        """The timer's one tick: whichever of the two views is open.

        A SINGLE ENTRY POINT rather than two timers, because `_viewing`
        holds one thing and two timers would be two answers to which
        one that is.
        """
        if self._viewing_live_session is not None:
            self._poll_session_view()
            return
        self._poll_thread_view()

    def _poll_session_view(self) -> None:
        """Redraw the viewed session if it has written anything new.

        Compared by the buffer's own CHARACTER COUNT, which is
        `_poll_thread_view`'s entry-count rule in the units this source
        has: a session's output only grows, and repainting every tick
        would fight the reader's scroll for nothing. The count is the
        buffer's `total`, not the length of the tail drawn -- a session
        past the tail bound has a tail that stops changing length while
        its content goes on moving, and comparing the drawn length would
        freeze the view exactly when it gets interesting.

        Best-effort, for `_poll_thread_view`'s reason: a timer can fire
        while a modal is up or while the app is being torn down.
        """
        session_id = self._viewing_live_session
        try:
            row = shell_sessions.sessions.row(session_id)
            if row is None:
                return
            if row.output_chars == self._viewed_entries:
                return
            self._paint_session_view(row, keep_place=True)
        except Exception:                                   # noqa: BLE001
            logger.exception("Could not refresh the session view.")

    def _poll_thread_view(self) -> None:
        """Redraw the viewed run if it has written anything new.

        Compared by ENTRY COUNT rather than by content: a repaint that
        happened every second would fight the reader's scroll position
        for no reason, and a replayed thread only ever grows.

        COUNTED AGAINST THE LAST REPLAY, not against the pane's own
        entries, and the two are not the same number in two reachable
        states -- in both of which this repainted on every single tick,
        which is the behaviour the paragraph above says it exists to
        avoid:

          * `/thinking` off. `_paint_entries` SKIPS a reasoning entry
            rather than dimming it (§44), so a run that thought is
            permanently one or more entries shorter on screen than in the
            archive.
          * an empty run. The placeholder above is an entry the archive
            does not have, so 0 never equalled 1.

        Best-effort, batch 66's rule on a new surface: this runs from a
        timer, so it can fire while a modal is up and while the app is
        being torn down. A failure to redraw must not take the session
        with it.
        """
        viewing = self._viewing_thread
        if viewing is None:
            return
        try:
            # §108 (PW2). The live record is read BEFORE the archive: a step
            # is persisted and then retired from the record, so a step that
            # lands between the two reads shows up as a new entry and is
            # repainted from the archive, never as a gap.
            snap = live_runs.runs.read(viewing)
            entries = replay_entries(viewing)
            drawn = self._viewed_live
            moved = (snap is not None and drawn is not None
                     and snap.step != drawn[0])
            if len(entries) == self._viewed_entries and not moved:
                self._draw_live_step(self._thread_view, viewing)
                return
            self._paint_thread_view(entries, keep_place=True)
        except Exception:                                   # noqa: BLE001
            logger.exception("Could not refresh the thread view.")

    @property
    def _thread_view(self) -> Transcript:
        """The read-only pane. HELD, for `_transcript`'s reason."""
        return self._held_widget(
            "_thread_view_widget", "#thread-view", Transcript)

    @property
    def _session_view(self) -> Transcript:
        """The session pane (§49, SS14). HELD, for `_transcript`'s reason.

        A THIRD PANE rather than a second use of `#thread-view`. The
        thread poll repaints that one from the archive, so a session
        drawn into it would be wiped by the next tick of a timer meant
        for something else -- and both panes being reset on close is
        then a statement rather than a hope.
        """
        return self._held_widget(
            "_session_view_widget", "#session-view", Transcript)

    @property
    def _call_view(self) -> Transcript:
        """The one-call pane (§55, TR10). HELD, for `_transcript`'s reason.

        A FOURTH PANE, and NOT for the reason above it. Nothing polls
        this view -- a one-shot call has nothing to stream (TR11) -- so
        the timer collision that forced `#session-view` apart does not
        arise. The reason here is naming: a pane called `#session-view`
        holding a `fetch_url` call is a name that lies, and the drift
        this record keeps closing starts exactly there.
        """
        return self._held_widget("_call_view_widget", "#call-view", Transcript)

    @property
    def _visible_transcript(self) -> Transcript:
        """Whichever pane the switcher is showing.

        For anything the harness says to the READER, as opposed to
        anything it says about the conversation. Only `#pane`'s current
        child is on screen, so a line written to the other one is not
        quieter than intended -- it is invisible, which is the state a
        deliberate click answered with silence reads as a broken feature.

        Derived from `_viewing`, like the switcher's `current`, the
        crumb's rows and the prompt's `disabled` flag, so it cannot drift
        into disagreeing with them about which pane is up.

        THREE-WAY SINCE §55 (TR10), and the call arm is tested FIRST of
        the two tuple kinds: `_viewing_thread` already discriminates the
        UUID, so the only thing left to tell apart is which tag a tuple
        carries, and naming the new one rather than defaulting to it
        keeps the session arm reading as it did.
        """
        if self._viewing is None:
            return self._transcript
        if self._viewing_thread is not None:
            return self._thread_view
        return (self._call_view if self._viewing_call is not None
                else self._session_view)

    @property
    def _viewing_thread(self):
        """The stored THREAD the viewer is showing, or None (§49, SS14).

        For the sites that mean a thread specifically -- the replay
        poll, the crumb chain -- as opposed to the sites that mean "the
        viewer is open". Both read `_viewing`, so there is still one
        fact; this is the question, not a second copy of the answer.
        """
        return self._viewing if isinstance(self._viewing, UUID) else None

    @property
    def _viewing_live_session(self):
        """The id of the LIVE session the viewer is showing, or None.

        Only a live one: a rebuilt view has nothing to re-read, so the
        poll must not run for it, and this is the predicate that says
        so (`_sync_view_poll`).
        """
        seen = self._viewing
        return (seen[1] if isinstance(seen, tuple) and seen[0] == _VIEW_LIVE
                else None)

    @property
    def _viewing_call(self):
        """The id of the CALL the viewer is showing, or None (§55, TR10).

        `_viewing_live_session`'s sibling, asked by the one site that has
        to tell the two tuple kinds apart. It is not a second fact: both
        read `_viewing`, which is still the only thing that knows what is
        open.
        """
        seen = self._viewing
        return (seen[1] if isinstance(seen, tuple) and seen[0] == _VIEW_CALL
                else None)

    @property
    def _crumb(self) -> ThreadCrumb:
        return self._held_widget("_crumb_widget", "#thread-crumb", ThreadCrumb)

    @property
    def _pane(self) -> ContentSwitcher:
        return self._held_widget("_pane_widget", "#pane", ContentSwitcher)

    @property
    def _raven(self) -> RavenPanel:
        """The mascot, HELD rather than queried per access.

        Same reason as `_usage_line` above: every event branch touches
        the raven (pause/resume/state), so the second event handled
        under a modal would have died one branch below where the usage
        line died. Nothing ever remounts it; the query remains as the
        fallback for an app that was constructed but never mounted.
        """
        return self._held_widget("_raven_widget", "#raven", RavenPanel)

    @property
    def _research_progress(self) -> ResearchProgress:
        """Live pipeline state, HELD rather than queried per access.

        Same reason as `_todo_panel`: on_pipeline_event_message runs on
        the UI thread off a worker's post, and an attended run can have
        a review-consent modal open while passes still report -- the
        exact shape that took the app down over the usage line. Nothing
        ever remounts it; the query remains as the fallback for an app
        that was constructed but never mounted.
        """
        return self._held_widget(
            "_progress_widget", "#research-progress", ResearchProgress)

    @property
    def _thinking_indicator(self) -> ThinkingIndicator:
        return self.query_one("#thinking-indicator", ThinkingIndicator)

    def _end_thinking(self) -> None:
        """Close a thinking span, whichever form it is being shown in
        (§38). Called by every non-thinking event, so both forms end at
        the same moment and a flipped tui.show_thinking cannot leave one
        of them running.

        Best-effort, #104's rule, and it is now about the INDICATOR
        alone: `_transcript` is held from on_mount and no longer cares
        which screen is active, but `_thinking_indicator` is still a
        query, so a modal on top still hides it (§27). An undrawable
        indicator must not be the reason an event handler dies mid-turn.
        The transcript half therefore runs where it used to be skipped,
        which is the right way round -- a thinking span left open under a
        modal was closed only by whatever wrote next.
        """
        try:
            self._transcript.end_thinking()
            self._thinking_indicator.stop()
        except NoMatches:
            pass  # nothing mounted to stop: shutdown, or a screen on top

    # -- input ---------------------------------------------------------------

    def _change_suggestions(self, panel, apply) -> None:
        """Change the slash panel, and keep the transcript where it was.

        The re-pin is the part that is not obvious. Measured: a panel
        opening under the transcript takes rows from it and textual does
        NOT re-pin the scroll -- `scroll_y` stayed at 41 while
        `max_scroll_y` grew 41 -> 53, so the newest twelve lines of the
        conversation scrolled silently out of view and came back only when
        the panel closed. Whether the reader was at the bottom is knowable
        only BEFORE the relayout, which is why it is captured here and
        restored after, and why a reader who had deliberately scrolled up
        is left where they were.

        Batch 56 is why this is a helper rather than a handler body: the
        panel's window slides, so ARROW KEYS resize it too -- measured, a
        seven-to-eight-row step unpins the transcript exactly as opening
        it does, and that one would repeat on most keypresses.
        """
        if panel is None:
            return
        try:
            transcript = self._transcript
            # ROADMAP_v3 §103: the pane's own follow flag, which is what
            # "the reader was at the bottom" means now, rather than a
            # second reading of the position that could disagree with it
            # while an end scroll is queued.
            pinned = transcript.following
        except NoMatches:                      # never mounted (see #104)
            transcript, pinned = None, False
        apply()
        if pinned:
            self.call_after_refresh(transcript.scroll_end, animate=False)

    def on_prompt_input_suggestions_changed(
            self, event: PromptInput.SuggestionsChanged) -> None:
        """The typed line changed, so the offered commands did.

        The panel comes off the event rather than out of a query: the
        prompt was handed it at mount, and #104's rule would otherwise
        make this raise the moment a modal is on top (a slash command that
        pushes a screen clears `.value`, which posts one of these).
        """
        panel = event.prompt.suggest
        self._change_suggestions(panel, lambda: panel.offer(event.matches, event.label))

    def on_prompt_input_suggestions_moved(
            self, event: PromptInput.SuggestionsMoved) -> None:
        """An arrow key, moving the highlight and possibly the window."""
        panel = event.prompt.suggest
        self._change_suggestions(panel, lambda: panel.move(event.delta))

    def on_prompt_input_submitted(self, event: PromptInput.Submitted) -> None:
        text = event.value.strip()
        if not text:
            event.prompt.value = ""
            return
        # ROADMAP_v3 §103 (SV1, the owner's choice). Anything submitted
        # takes the reader back to the bottom so they see it land: a
        # message, a command, and a message refused because a turn is
        # running -- its refusal is drawn at the bottom too. An empty Enter
        # sends nothing and moves nothing.
        self._transcript.follow()
        # Clear AFTER the busy check, not before. /research holds _busy
        # for a whole ten-pass pipeline, so a follow-up typed during one
        # was wiped and had to be retyped from memory.
        #
        # BATCH 265 (SS2 as amended, the owner's choice). A message sent
        # while the turn's background sessions run is no longer held back
        # by them: between replies the wait takes it and it gets a turn of
        # its own, and during a reply it is refused as during any turn.
        # Taken FIRST, because `_busy` is true through the whole wait and
        # the funnel would otherwise refuse it for that.
        handed = (not text.startswith("/")
                  and self._hand_to_wait(text))
        if not text.startswith("/") and not handed and \
                self.refuse_if_occupied("send a message", by_sessions=False):
            return
        event.prompt.value = ""
        # Batch 63. AFTER the busy refusal above, which returns without
        # clearing -- a message that was never sent is not something to
        # recall. Before the dispatch, so a command that fails is still
        # there to be corrected, which is most of why this exists.
        was_empty = not self._history
        self._history.remember(text)
        if was_empty:
            # The Footer recomposes off the screen's bindings signal and
            # nothing else here raises it, so without this the two
            # entries stay grey for the session while the keys work --
            # `action_arm_quit` carries the same comment for the same
            # reason. Guarded on the transition because that is the only
            # time the answer changes: a history never empties.
            self.refresh_bindings()
        if handed:
            # The worker leaves the wait and `on_turn_finished` runs it,
            # so nothing is drawn here: its `you ›` line is the turn's
            # own, written when the turn starts and not before.
            return
        if text.startswith("/"):
            name, _ = parse_slash_command(text)
            # CONTAINED HERE, not inside CommandRegistry.dispatch, and the
            # split is the same one that keeps policy out of
            # tools/registry.py: the registry is MECHANISM, and what a
            # broken command does to the shell is the shell's decision.
            #
            # Without this, a handler's exception reached Textual's
            # `_handle_exception` and exited the whole application --
            # transcript, thread view and session with it -- because the
            # handler runs on the UI thread inside a message handler.
            # Reachable by one mistyped line in a file a PROJECT ships:
            # a non-string element in `additional_tools` parses clean
            # (only `isinstance(tools, list)` is checked) and crashes
            # `/skill` with an AttributeError (batch 135).
            #
            # `AGENTS.md` states the rule one layer down -- "A raising tool
            # must not kill the run. `dispatch()` wraps the handler call and
            # turns any exception into `{"error": ...}`, logged at ERROR with
            # the traceback so a real bug stays findable" -- and
            # tui/commands.py's own docstring claims kinship with that
            # module ("the same mechanism-vs-policy split tools/registry.py
            # already uses for tools") while inheriting none of its
            # containment. This is the layer above having the same property.
            #
            # `logger.exception`, so the traceback reaches logs/app.log
            # through the redacting formatter and a real bug stays findable.
            try:
                handled = commands.dispatch(self, text)
            except Exception:  # noqa: BLE001 -- see the comment above
                logger.exception("The /%s command handler raised.", name)
                self._transcript.write_error(
                    f"/{name} failed. The error is in logs/app.log; the "
                    f"session is intact."
                )
                return
            if not handled:
                # §89: a command the CLI has and this shell does not is
                # not a typo, so it gets the catalog's reason instead.
                self._transcript.write_error(
                    absent_reason(name, TUI)
                    or f"Unknown command /{name}. Try /help."
                )
            return
        self.run_agent_turn(text)

    # -- the turn ------------------------------------------------------------

    def _file_completion(self, text, cursor):
        mention = active_mention(text, cursor)
        if mention is None:
            return None
        typed = active_mention(text[:cursor], cursor)
        matches, label = self._mention_index.matching(typed.path if typed else mention.path)
        return mention, matches, label

    def _refresh_mention_index(self) -> None:
        # No filesystem work on this timer. Successful writes, including
        # subagent writes, set the producer's dirty event (§54 AT2).
        if self._mention_scan_running or not self._mention_index.dirty.is_set():
            return
        self._mention_scan_running = True

        def work():
            try:
                self._mention_index.refresh()
            finally:
                self.post_message(FileMentionsReady())

        self.run_worker(work, thread=True, exit_on_error=False, name="file-mentions")

    def on_file_mentions_ready(self, event: FileMentionsReady) -> None:
        self._mention_scan_running = False
        prompt = self.screen_stack[0].query_one("#prompt", PromptInput)
        if prompt._suggest_enabled:
            prompt.refresh_suggestions()

    def run_agent_turn(self, user_input: str) -> None:
        self._busy = True
        self._transcript.write_user(user_input)
        # #104. FIRST touch of `self.memory` on the UI thread, so it is
        # also where the lazy ConversationMemory() gets constructed and
        # its ConversationThread row written. Both the construction and
        # the append are storage, and an uncaught failure here reaches the
        # message pump rather than failing the turn.
        #
        # `_busy` is reset on the way out: it was set two lines up, and
        # leaving it True on a failure wedges the shell into refusing
        # every later turn with "Still working" for a turn that never
        # started.
        try:
            # §49 (SS2/SS19). BEFORE the user's own message, so the model
            # reads what it missed beside what was just said rather than
            # as a turn of its own -- which is the whole point of holding
            # it: a session the user stopped themselves is not worth a
            # model call on its own. `note_user_input` then resumes waking
            # for whatever is still live.
            self._deliver_held(self.memory.thread_id)
            shell_sessions.sessions.note_user_input(self.memory.thread_id)
            self.memory.add_user_message(user_input)
        except Exception as e:                              # noqa: BLE001
            self._busy = False
            self._transcript.write_error(
                f"Could not start the turn: {e}")
            return

        # §18: a session-scoped active agent supplies the system prompt,
        # the ToolContext, and model/provider/max_steps overrides. With
        # none active this is the default harness run (base + catalogs).
        # core.loop.agent_turn since §89, so the CLI's /agent makes the
        # same turn of an agent that this does.
        turn = agent_turn(self.active_agent, self.model, self.provider_name,
                          self.active_skills)
        context, model, provider = turn.context, turn.model, turn.provider_name
        max_steps = turn.max_steps
        base_prompt = turn.system_prompt
        if base_prompt is None:
            base_prompt = system_prompts.with_catalogs(
                with_persona(DEFAULT_SYSTEM_PROMPT, model, provider),
                self.active_skills)
        # Goal, memories, refs, checklist, file mentions and the active
        # skill bodies, in that order and all outside with_catalogs (K6):
        # one assembly for every conversation prompt (#9, A80).
        prompt = session_tiers(base_prompt, self.memory,
                               agent_built=self.active_agent is not None,
                               active_skills=self.active_skills)

        # §23: the SAME channel the research path uses. The chat turn used
        # to hand the loop a bare queue and push its modal from
        # on_loop_event, which meant two code paths for one exchange -- and
        # the event-driven one could not carry a question with more than
        # two answers. The worker now blocks inside the channel's `ask`,
        # exactly as an attended research pass already did.
        channel = self.response_channel()
        memory = self.memory

        # A FACTORY, not a generator, since §49. A wake turn is this turn
        # continuing (SS5), so it has to run with the same prompt, model,
        # channel and activity -- and the only way to guarantee that is to
        # build both from one closure instead of assembling the facts a
        # second time somewhere else. `wake_conversation` is deliberately
        # not called here: it drains, and its own docstring says the TUI
        # builds its own generator, as it does for a user's turn.
        def _turn():
            return RunAgentLoop._run(
                memory,
                prompt,
                provider,
                model,
                context,
                max_steps,
                # #4: the TUI turn runs on the configured spend cap, same as
                # every other path. _SPEND_UNSET would resolve it too; passing
                # the resolved value explicitly keeps this direct-_run call
                # honest about what it is doing.
                config_loader.spend_cap(),
                effort=self.effort,
                response_channel=channel,
                # ROADMAP_v3 §61. Beside the channel, because it is the
                # same kind of thing: an out-of-band object this turn
                # needs where a LoopEvent cannot reach. A wake turn is
                # this turn continuing (SS5) and is built from this same
                # closure, so it inherits the switch for free.
                cancel=self._cancel,
                # Batch 59. Rides beside the response channel because it is the
                # same kind of thing: an out-of-band object handed down to a
                # run that happens inside a tool call, where a LoopEvent cannot
                # reach. This is the route by which a spawn -- and a spawn
                # inside that spawn -- becomes a row in the sidebar.
                activity=self._activity,
            )

        def _wake(text: str, record: dict):
            """The harness row, then a turn that answers it."""
            memory.add_harness_message(text, record)
            return _turn()

        # ROADMAP_v3 §61. One token per turn, and built HERE rather than
        # at the top: the early return above leaves `_busy` False for a
        # turn that never started, and a token built before it would
        # outlive that turn -- arming escape with nothing to stop, and
        # staying armed until the next turn replaced it. Past every
        # return in this function, so the token exists only once a worker
        # is about to. Cleared in on_turn_finished beside
        # `_permission_channel`, which has exactly this lifetime.
        #
        # `_turn()` reads it when the WORKER calls it, below, so building
        # it here rather than above changes nothing about the handoff.
        self._cancel = CancelToken()
        thread_id = getattr(memory, "thread_id", None)
        self.run_worker(
            lambda: self._consume(_turn(), thread_id=thread_id, wake=_wake),
            thread=True,
            exit_on_error=False,       # §16 AC3 — see the module docstring
            name="agent-turn",
        )

    def _consume(self, generator, thread_id=None, wake=None) -> None:
        """Drain the generator on the worker thread, forwarding every event,
        then stay for whatever background sessions the turn started.

        The try/except is not redundant with on_worker_state_changed: an
        exception here leaves the UI mid-turn (busy flag set, raven stuck on
        whatever it was doing), and only this frame knows the turn is over.
        The handler below still fires and is what surfaces the message.

        `consuming()` WRAPS THE WHOLE THING, and it has to be entered here
        rather than at the call site: it is a ContextVar, threads do not
        inherit their parent's context, and the generator runs on this
        thread. That mark is what SS17 checks -- without it a session
        started from the TUI is refused, which is exactly what the TUI did
        until this batch, because nothing in `tui/` had ever entered it.

        The wait is INSIDE the worker and before `TurnFinished`, which is
        what keeps `_busy` true across it. That is not a side effect but
        the mechanism: SS2 holds the commands that would change what the
        wait is waiting for, and `_busy` already refuses them everywhere
        `refuse_if_occupied` asks. A plain message is the exception since
        batch 265 (SS2 as amended): `_hand_to_wait` takes it between
        replies, and it gets a turn of its own once this frame returns.
        """
        error = None
        try:
            with shell_sessions.consuming():
                for event in generator:
                    self.post_message(LoopEventMessage(event))
                if wake is not None and thread_id is not None:
                    self._wait_for_sessions(thread_id, wake)
        except BaseException as e:   # noqa: BLE001 — re-raised below
            error = e
        finally:
            self.post_message(TurnFinished(error))
        if error is not None:
            raise error

    def _wait_for_sessions(self, thread_id, wake) -> None:
        """Hold the worker until this thread's sessions are done, running a
        turn for each batch of results (§49, SS2/SS5).

        main.py's `_wait_for_sessions` is the same loop for the CLI, and
        the two are deliberately not shared: that one owns a REPL and
        prints, this one owns a worker and posts. What they DO share is
        the manager -- `wait_for_wake`, `suspended`, `pending` -- which is
        where the policy actually lives, so neither can drift on the part
        that matters.

        A KILL DOES NOT END THE WAIT. Killing a session produces a `killed`
        event like any other, and the loop keeps going until nothing is
        live and nothing is pending, so the results of what the user
        stopped are still delivered rather than dropped on the floor.

        A MESSAGE DOES (batch 265, SS2 as amended). One sent between replies
        is taken by `_hand_to_wait`, and the loop leaves with the sessions
        still running so `on_turn_finished` can give it a turn of its own;
        that turn ends in this loop again, which is where what landed in
        the meantime wakes. The phase says which side of a reply the loop
        is on, and it is set under `_wait_lock` because the UI thread takes
        a message on the strength of it.
        """
        with self._wait_lock:
            self._wait_phase = _WAIT_IDLE
        try:
            self._wait_until_done(thread_id, wake)
        finally:
            with self._wait_lock:
                self._wait_phase = None

    def _wait_until_done(self, thread_id, wake) -> None:
        """`_wait_for_sessions`'s loop, with its phase already set."""
        sessions = shell_sessions.sessions
        # ROADMAP_v3 §97 (UF1). Whether the meter has been told this stretch
        # is a wait, so it is told once per stretch rather than per second.
        waiting = False
        while True:
            # `waited_on`, not `live_for` (batch 265): an interactive shell
            # is not waited on (SS25), and `wait_for_wake` already answers
            # None at once for one -- so counting it here spun this loop
            # for as long as the shell stayed open.
            if not sessions.waited_on(thread_id) and \
                    not sessions.pending(thread_id):
                return
            # BATCH 145. The SAME rule as `sessions.closing`
            # below, one step earlier in the same teardown: the flag means
            # main.py's `finally` is about to do the killing, and the row
            # saying what became of these sessions is written by the quit
            # path rather than by a turn. Two teardown signals, one answer.
            #
            # Without it the quit gesture answered itself with a hang.
            # `closing` is set only by `SessionManager.close()`, reached
            # from `main.py`'s `finally` -- which runs AFTER `run_tui()`
            # returns, and `run_tui()` is `App.run()`, which does not
            # return while this worker is alive. So the only thing that
            # would have stopped this loop ran after the thing it was
            # waiting on. Measured: with one live session and the flag up,
            # the worker was still spinning after 111 `wait_for_wake`
            # calls; the same run via `closing` returned after 13.
            #
            # ABOVE the cancel branch, deliberately. A quit sets both this
            # flag and the cancel token (batch 145), and the cancel branch
            # posts "their results will arrive with your next message" --
            # true for escape, false for a quit, where there is no next
            # message. Whichever is tested first decides what the user is
            # told, so the order is the message.
            if self._shutting_down:
                return
            if sessions.closing:
                # The harness is on its way out and `_close_sessions` is
                # killing these. `wait_for_wake` returns None instantly
                # once that flag is up, so without this the loop spins at
                # full speed through teardown -- and there is nothing left
                # to wake, since the row saying what became of them is
                # written by the quit path rather than by a turn.
                return
            # ROADMAP_v3 §61 (CN2), this shell's drain. A turn that was
            # stopped must not be followed by a wake turn answering the
            # sessions it started -- that is the same turn continuing
            # (SS5), and the user asked for it to end.
            #
            # The sessions are LEFT RUNNING and their results HELD, which
            # is the suspension path immediately below arriving by a
            # different route: escape stops the conversation, ctrl+b
            # stops the sessions, and neither quietly does the other's
            # job. SS19 then delivers what they produced with the user's
            # next message.
            #
            # BELOW the two teardown tests since batch 145, and the
            # comment above them says why: a quit sets the cancel token
            # too, and this branch's message promises a next message that
            # a quit will never have.
            if self._cancel is not None and self._cancel.cancelled:
                self.post_message(SessionNote(
                    "system",
                    "— stopped; background sessions are still running "
                    "and their results will arrive with your next "
                    "message —"))
                return
            if self._message_is_waiting():
                # Batch 265. The user's message is next, and this loop is
                # not where it runs: `on_turn_finished` gives it a turn.
                # The meter may be left paused (§97 UF1), as on every
                # return below: TurnFinished stops it, and the message's
                # turn starts a fresh one.
                return
            if not waiting:
                self.post_message(SessionWait(True))
                waiting = True
            batch = sessions.wait_for_wake(
                thread_id, timeout=1.0, stop=self._message_is_waiting)
            if batch is None:
                if sessions.suspended(thread_id):
                    # SS2's consecutive-wake limit. The block lifts here,
                    # so this message has to name what happens next: the
                    # results are not lost, they are held for the next
                    # thing the user says.
                    self.post_message(SessionNote(
                        "system",
                        "— no further automatic replies until you say "
                        "something; results will arrive with your next "
                        "message —"))
                    return
                continue
            with self._wait_lock:
                if self._handed_message is not None:
                    # Batch 265. The message and this batch reached the
                    # shell together, and the owner's rule is that the
                    # message goes first: the batch goes back, and wakes
                    # after the turn the message gets.
                    sessions.put_back(thread_id, batch)
                    return
                self._wait_phase = _WAIT_WAKE
            text, record = session_wake.build_wake(batch)
            # §97 (UF1). The wake turn is the model writing again.
            self.post_message(SessionWait(False))
            waiting = False
            # ITS FIRST LINE, matching core/replay.py's rule for the same
            # row: the rest is program output the model was given, which
            # can run to thousands of lines and would bury the
            # conversation it interrupted. Posted BEFORE the turn's own
            # events, and the queue is FIFO from one thread, so the
            # harness line cannot land under the answer it prompted.
            self.post_message(SessionNote(
                "wake", text.split("\n", 1)[0].strip()))
            for event in wake(text, record):
                self.post_message(LoopEventMessage(event))
            with self._wait_lock:
                self._wait_phase = _WAIT_IDLE

    def on_session_note(self, message: SessionNote) -> None:
        self._transcript.write_role(message.role, message.text)

    def on_session_wait(self, message: SessionWait) -> None:
        """ROADMAP_v3 §97 (UF1): pause or resume the rate's clock."""
        if self._meter is None:
            return
        self._meter.set_waiting(message.waiting, monotonic())
        self._refresh_meter()

    def _deliver_held(self, thread_id) -> None:
        """Results held for the user's next message (§49, SS2/SS19): past
        the consecutive-wake limit, or from a kill the user made between
        turns.

        `add_harness_message`, NOT main.py's `append_harness_row`. The two
        write the same row, and the difference is whether this process
        holds a ConversationMemory for the thread -- the CLI does not
        between turns, and the TUI always does. Writing through storage
        here would leave the live memory one row short of what was
        persisted, so the turn about to run would send the model a history
        missing the very results it is being handed.

        On the UI thread, with run_agent_turn's storage guard around it:
        this is a database write, and a failure has to fail the turn
        rather than reach the message pump.
        """
        held = shell_sessions.sessions.take_held(thread_id)
        if not held:
            return
        text, record = session_wake.build_held(held)
        self.memory.add_harness_message(text, record)
        self._transcript.write_role("wake", text.split("\n", 1)[0].strip())

    def run_one_shot(self, agent, message: str) -> None:
        """Run ONE turn in the CURRENT thread under a different agent's
        system prompt (§18 /grill-me: the agent sees the live history
        directly, no digest loss). Uses continue_conversation so the
        exchange persists into the thread; the live memory is reloaded
        when the result lands so the next streaming turn sees it too.

        This method owns the WHOLE assembly (#109/#170), because prompt
        facts and run facts must come from one answer: a system_prompt
        built by the caller would have to guess whether the turn can
        ask, and #170 is exactly what that guessing produced — a prompt
        advertising tools a headless run could not call, beside a schema
        list that knew better. The channel exists before any of the
        prompt is built, and every layer after reads it.
        """
        self._busy = True
        self._raven.state = ravens.THINKING
        # #104, same shape as run_agent_turn: this can be the first touch
        # of `self.memory`, and it runs on the UI thread.
        try:
            thread_id = self.memory.thread_id
        except Exception as e:                              # noqa: BLE001
            self._busy = False
            self._raven.state = ravens.IDLE
            self._transcript.write_error(f"Could not open the thread: {e}")
            return
        model, provider = self.model, self.provider_name
        # §23/§25. Attended, like every other TUI turn (#170 D1): the
        # human is at the keyboard, so gated tools stay advertised AND
        # promptable instead of silently vanishing for this one command.
        channel = self.response_channel()
        authorization = RunAuthorization(provider=channel)
        callable_only, granted = advertisement_facts(
            response_channel=channel)
        base_prompt = agent_turn(
            agent, model, provider, self.active_skills, one_shot=True,
            callable_only=callable_only, granted=granted).system_prompt
        # The same tiers as a turn (#9, A80). Agent-built, so no second
        # copy of the memories system_prompt_for() already appended (M13);
        # the message is passed because continue_conversation writes it
        # later, on the worker. K1 holds here too (review §19-20 f22): an
        # activated skill governs the /grill-me turn in the same thread.
        prompt = session_tiers(base_prompt, self.memory, agent_built=True,
                               mention_text=message,
                               active_skills=self.active_skills)

        def work() -> None:
            error = None
            text = None
            notices = []
            try:
                response = RunAgentLoop.continue_conversation(
                    thread_id=thread_id,
                    message=message,
                    system_prompt=prompt,
                    model=model,
                    provider_name=provider,
                    effort=self.effort,
                    authorization=authorization,
                    # continue_conversation drains its own loop, so this
                    # channel is the ONLY way a subagent spawned inside a
                    # /grill-me turn is visible at all.
                    activity=self._activity,
                )
                text = response.text
                notices = list(getattr(response, "notices", ()) or ())
            except BaseException as e:  # noqa: BLE001 — reported, re-raised
                error = e
            self.post_message(OneShotFinished(text, error, notices))
            if error is not None:
                raise error

        self.run_worker(
            work, thread=True, exit_on_error=False, name="one-shot",
        )

    def _render_notice(self, notice: dict) -> None:
        """ONE renderer for a notice dict, on every route that has one.

        Extracted from on_loop_event_message so the one-shot path (#172)
        drives the same branch instead of growing a second opinion about
        what a compaction_blocked looks like. The todo panel re-reads
        thread state here -- the event says when, the thread says what --
        which is also why callers must have reloaded the memory BEFORE
        rendering."""
        transcript = self._transcript
        if notice["kind"] == "todo_changed":
            # §23 slice 2 (AC4). PANEL ONLY, no transcript line: the
            # list changes several times in a turn, and in an
            # append-only transcript that is a column of near-identical
            # lines -- §26 made the same call for `pass_activity`.
            self.refresh_todo_panel()
        elif notice["kind"] in ("compaction_failed",
                                "compaction_blocked"):
            transcript.write_error(f"— {notice['text']} —")
        elif notice["kind"] == HARNESS_REASONING_ONLY:
            # ROADMAP_v3 §95 (RO5). The harness wrote a row asking the
            # model to follow its reasoning-only reply, and this notice's
            # text IS that row's first line -- so it is drawn the way
            # replay draws the row, and a resumed thread shows the line
            # the live turn showed, in the same role.
            transcript.write_role("wake", notice["text"])
        elif notice["kind"] in (HARNESS_EMPTY_REPLY, EMPTY_REPLY_END):
            # ROADMAP_v3 §126 (NR6). The empty step streamed nothing, so
            # its line is drawn here, first, as replay draws the stored
            # row; then the ask in RO5's role, or the end notice.
            transcript.write_role("system", EMPTY_REPLY_LINE)
            if notice["kind"] == HARNESS_EMPTY_REPLY:
                transcript.write_role("wake", notice["text"])
            else:
                transcript.write_system(f"— {notice['text']} —")
        else:
            transcript.write_system(f"— {notice['text']} —")

    def on_one_shot_finished(self, message: OneShotFinished) -> None:
        self._busy = False
        self._write_turn_time()
        self._raven.resume_animation()
        self._raven.state = ravens.IDLE
        if message.error is not None:
            self._write_failure(message.error)
            return
        # Reload so the grill exchange is in the live history for the
        # next streaming turn.
        #
        # #104. A message handler, so it runs on the UI thread. The
        # failure this contains is not fatal to the session in any sense:
        # the exchange is already PERSISTED (continue_conversation wrote
        # it), so all a failed reload costs is that the next streaming
        # turn will not see it in live history. Reported, not raised.
        try:
            self.memory = ConversationMemory(thread_id=self.memory.thread_id)
        except Exception as e:                              # noqa: BLE001
            self._transcript.write_error(
                f"Could not reload the thread after the one-shot: {e}. The "
                f"exchange is saved; this session's next turn may not see "
                f"it in context.")
        # BEFORE the answer, because that is when they happened -- and
        # after the reload above, so refresh_todo_panel reads the state
        # the turn actually left behind (#172).
        for notice in message.notices:
            self._render_notice(notice)
        # write_answer, not write(): a one-shot answer is a model answer,
        # and rendering it as a bare row left it unlabelled, uncoloured,
        # outside the entry log and therefore invisible to /copy. That is
        # also all this path has to do for /copy last now -- the entry IS
        # the record.
        self._transcript.write_answer(message.text or "")

    def refresh_usage_line(self) -> None:
        """#4: repaint the sidebar usage line from thread state.

        The same split as refresh_todo_panel -- the event says when, the
        memory says what. on_loop_event_message calls this per event;
        update_usage's change-guard makes per-token-delta calls nearly
        free, since both figures only move at step boundaries.
        """
        if self._memory is None:
            return
        # The threshold this thread is actually measured against, resolved
        # through the same function _maybe_compact uses so the denominator
        # can never disagree with the number that fires. working_set by
        # construction: this line renders the CHAT thread the user is
        # looking at, and a chat thread is never in backstop mode.
        # Contained -- a usage line must not be the reason a turn dies.
        from core import session

        try:
            _, ceiling = compaction.thresholds(
                self.model, provider_name=self.provider_name)
            # Batch 119. The same function thresholds() derives from, so
            # the two figures on this line cannot disagree about which
            # window they mean -- and it is cache-only plus a dict lookup,
            # with the fallback WARNING already deduplicated per model, so
            # asking per repaint costs nothing new.
            window = compaction.context_limit(self.model, self.provider_name)
        except Exception:  # noqa: BLE001 -- see above
            ceiling = window = 0
        overridden = session.trigger_for(self.provider_name, self.model) is not None
        self._usage_line.update_usage(
            self._memory.billed_tokens, self._memory.last_input_tokens,
            ceiling, overridden, window,
            estimated=self._memory.input_tokens_estimated)

    def refresh_network_line(self, force: bool = False) -> None:
        """ROADMAP_v3 §53 (IO13): repaint the network meters' line.

        AT MOST ONCE A SECOND unless forced. The per-event path calls this
        on every token delta, and a meter's state is a walk over its
        buckets -- cheap once, not cheap a hundred times a second for a
        figure that only moves when a request starts or a chunk lands.
        Forced on mount and on a final response, so a turn always ends
        with the line current.

        Contained, like the usage line: a sidebar figure must never be the
        reason a turn dies.
        """
        widget = self._network_widget
        if widget is None:
            return
        now = monotonic()
        if not force and now - self._network_drawn_at < 1.0:
            return
        self._network_drawn_at = now
        try:
            from tools.builtin import _net_common

            widget.update_meters(_net_common.states())
        except Exception:  # noqa: BLE001 -- see above
            logger.debug("network line refresh failed", exc_info=True)

    def on_agent_stack_changed(self, message: AgentStackChanged) -> None:
        """The sink spoke. Runs on the UI thread."""
        self._agent_stack = message.stack
        self._agent_finished = list(getattr(message, "finished", ()))
        # ROADMAP_v3 §108. A research pass opens a span no tool call
        # started, named for the pass, and binds it the moment its thread
        # exists -- before its first model call, when no pipeline event can
        # say so. That is how its research row learns the thread it opens
        # and reads its live figures from.
        for row in message.stack:
            if row.call_id is None and row.thread_id is not None:
                self._research_progress.bind_thread(row.name, row.thread_id)
        # §47. A running child's thread reaches the transcript's spawn
        # LINE through here: the span knows which call started it and
        # `bind` gave it a thread, so the pairing exists before the
        # tool result does. Accumulated rather than replaced -- a row
        # leaves the stack the moment its run ends, and the line it
        # belongs to stays on screen for the rest of the session.
        for row in message.stack:
            if row.call_id and row.thread_id is not None:
                self._spawn_threads[str(row.call_id)] = str(row.thread_id)
        self.refresh_agent_panel()
        self._sync_sidebar_timer()
        # §47. This is the ONLY signal that a viewed run has finished --
        # a child's own events are drained internally, so its span
        # closing is what the shell learns. Without this the poll would
        # go on re-reading a thread nothing is writing to any more.
        self._sync_view_poll()

    def on_session_rows_changed(self, message: SessionRowsChanged) -> None:
        """The session sink spoke. Runs on the UI thread (§49, SS14).

        AN OLDER SET THAN THE PANEL SHOWS CHANGES NOTHING (ROADMAP_v3
        §121, SN1) -- not the panel, and not the view, the poll or the
        bindings below, which a newer set has already brought up to
        date."""
        if not self.refresh_session_panel(message.rows):
            return
        # SS14: a session that just finished changes its row's mark --
        # and the view of it, if one is open, is now showing a state
        # that has moved. Repainted here because
        # this is the only signal: the poll stops the moment the session
        # stops being live, so without this the view would keep the last
        # tick's "running" header for good.
        session_id = self._viewing_live_session
        if session_id is not None:
            for row in message.rows:
                if row.id == session_id:
                    self._paint_session_view(row, keep_place=True)
                    break
        self._sync_view_poll()
        # §49 (SS2). ctrl+b is bound only while something is running, so
        # the footer entry appears and goes with the sessions themselves.
        self.refresh_bindings()

    def refresh_session_panel(self, rows) -> bool:
        """Redraw the session panel from a set of rows, unless the panel
        already shows a newer one. Whether it redrew.

        ONE function for the sink's handler and the mount-time seed, for
        `refresh_agent_panel`'s reason: two writers of one widget is how
        the two come to draw it differently.

        THE NUMBERS ARE COMPARED HERE TOO (ROADMAP_v3 §121, SN1), not only
        in the manager, which hands the sink its sets in order. This
        app's queue does not keep that order: a message posted on the UI
        thread is handled before one another thread posted first
        (measured, three of three), and `note_user_input` posts from the
        UI thread. The mount-time seed is numbered as well, so a set
        taken before it and handled after it is not drawn over it. A set
        with no number -- built by hand -- is drawn.

        THE FILTER IS HERE, which is SS14's -- the message carries
        everything the manager holds, so this is the one place that
        decides what a reader sees. Since batch 258 that is every running
        session as it started, then the PANEL_FINISHED_SHOWN most recent
        finished ones, newest first. It was running only, and a session
        then left the panel at the moment it ended -- which is also the
        moment its wake starts the agent's next turn, so the row seemed
        to be taken by the turn.
        """
        generation = getattr(rows, "generation", None)
        if generation is not None:
            if generation <= self._session_rows_drawn:
                return False
            self._session_rows_drawn = generation
        live = [row for row in rows
                if row.state in shell_sessions.LIVE_STATES]
        finished = sorted(
            (row for row in rows
             if row.state not in shell_sessions.LIVE_STATES),
            key=lambda row: row.finished_mono or 0.0,
            reverse=True)[:PANEL_FINISHED_SHOWN]
        self._session_panel.show(_panel_rows(live) + _panel_rows(finished))
        self._sync_sidebar_timer()
        return True

    def _sync_sidebar_timer(self) -> None:
        """Run the sidebar's clock exactly while a panel has a running row
        (ROADMAP_v3 §108).

        ONE TIMER FOR THREE PANELS, so the research, agent and session
        rows spin in step and a sidebar with nothing running costs nothing:
        ThinkingIndicator's rule that a tick against nothing is the idle
        redraw loop `pause_animation` exists to avoid. At the spinner's
        rate while `tui.animations` is on; once a second while it is off,
        for the research panel's elapsed and waiting figures alone.
        """
        wanted = any(_answers_yes(running) for running in (
            lambda: self._research_progress.running(),
            lambda: bool(self._agent_stack),
            lambda: self._session_panel.running()))
        # `getattr`, because a test may build this app without __init__ and
        # drive one of the panels' writers directly.
        timer = getattr(self, "_sidebar_timer", None)
        if wanted and timer is None:
            interval = (SPINNER_INTERVAL if getattr(self, "_animations", True)
                        else 1.0)
            try:
                self._sidebar_timer = self.set_interval(
                    interval, self._tick_sidebar)
            except Exception:  # noqa: BLE001 -- no running app to time on
                logger.debug("Could not start the sidebar clock.",
                             exc_info=True)
        elif not wanted and timer is not None:
            timer.stop()
            self._sidebar_timer = None

    def _tick_sidebar(self) -> None:
        """One tick of the sidebar's clock. Best-effort, for the view
        poll's reason: a timer can fire while a modal is up or the app is
        being torn down."""
        self._sidebar_frame = getattr(self, "_sidebar_frame", 0) + 1
        frame = (self._sidebar_frame if getattr(self, "_animations", True)
                 else None)
        try:
            self._research_progress.tick(frame)
            if frame is not None:
                panel = self.query("#agent-panel").first(AgentPanel) \
                    if self.query("#agent-panel") else None
                if panel is not None:
                    panel.tick(frame)
                self._session_panel.tick(frame)
        except Exception:                                   # noqa: BLE001
            logger.debug("Could not tick the sidebar.", exc_info=True)

    @property
    def _session_panel(self) -> SessionPanel:
        """The sidebar's session panel. HELD, for `_transcript`'s reason."""
        return self._held_widget(
            "_session_panel_widget", "#session-panel", SessionPanel)

    def can_cycle_agent(self) -> bool:
        """Whether shift+tab in the prompt means "next agent" (§59 UI2).
        The prompt asks this from `check_action`; the answer lives with
        /agent in `agents/tui_commands.py`."""
        return agent_commands.can_cycle()

    def cycle_agent(self) -> None:
        """shift+tab in the prompt: the next stop of `agent_cycle`."""
        agent_commands.cycle_agent(self)

    def refresh_agent_panel(self) -> None:
        """Redraw the panel from the two facts that make it up: the
        session's active agent (an /agent switch) and the spans open right
        now. ONE function, called from both writers -- the sink's handler
        above and /agent -- so the panel cannot be shown a stack without
        its root, or a root without its stack.

        `query`, not `query_one`: the sink posts from a worker thread, so
        an exit landing while the app is being torn down would raise
        NoMatches out of a message handler on a DOM that no longer has the
        widget. Measured -- a turn whose spans close as the app closes,
        which is exactly what an interrupted run looks like. The same
        shape as removing the log handler in on_unmount: a message can
        outlive the thing it is about.
        """
        panel = self.query("#agent-panel").first(AgentPanel) \
            if self.query("#agent-panel") else None
        if panel is None:
            return
        name = self.active_agent.name if self.active_agent else None
        # `self._memory`, NOT `self.memory`: the property CREATES a
        # thread on first use, and painting a panel must not be what
        # starts a conversation -- refresh_goal_banner's rule, and the
        # reason this reads the field. None before the first turn, which
        # draws a root row that is simply not armed.
        root = getattr(self._memory, "thread_id", None)
        panel.show(name, self._agent_stack, root,
                   finished=getattr(self, "_agent_finished", ()))

    def restyle_sidebar(self) -> None:
        """Re-render the Rich-styled sidebar widgets after a /theme
        (#183).

        tcss-styled surfaces (the ravens, borders, the prompt) restyle
        the moment app.theme changes; the Rich-rendering ones do not --
        Transcript has rerender() for the same reason, and these are the
        sidebar's equivalent. UsageLine is deliberately absent: its only
        role is `system` -- dim italic, colourless -- so there is nothing
        to restyle, and a guard-skipped update would be machinery
        pretending to work.
        """
        self.refresh_goal_banner()
        self.refresh_todo_panel()
        self._research_progress.restyle()
        # Batch 59. A Rich-styled sidebar widget like the two above it, so
        # it needs the same poke -- tcss reaches the panel's box and not
        # the styles inside its Text.
        self.query_one("#agent-panel", AgentPanel).restyle()
        # §49 (SS14). Its neighbour, with its neighbour's problem: the
        # armed row styles are Rich's, so a /theme would leave the panel
        # in the old palette and -- worse -- the arming is carried in the
        # same Style, so a redraw is also what keeps the rows clickable.
        self.query_one("#session-panel", SessionPanel).restyle()
        # §47. In #main rather than the sidebar, but the same kind of
        # surface and the same problem: Rich styles resolved per draw,
        # which tcss cannot reach inside.
        self.query_one("#thread-crumb", ThreadCrumb).restyle()

    def on_loop_event_message(self, message: LoopEventMessage) -> None:
        event = message.event
        transcript = self._transcript

        if logger.isEnabledFor(logging.DEBUG):
            # Batch 78. The ordering breadcrumbs: which event shapes were
            # handled, and how many screens were on the stack -- the two
            # facts the spawn crash needed and neither shell recorded. A
            # permission_request posted before its modal is pushed is
            # handled after, and only the depth says so. Kind flags only,
            # never payloads (params/answers stay out of the file); off
            # by default so the per-token hot path pays one predicate.
            kinds = ",".join(kind for kind, present in (
                ("token", event.token_delta),
                ("thinking", event.thinking_delta),
                ("call", event.tool_call_start),
                ("result", event.tool_result),
                ("notice", event.notice),
                ("ask", event.permission_request),
                ("final", event.final_response is not None),
            ) if present)
            try:
                depth = len(self.screen_stack)
            except Exception:  # noqa: BLE001 -- no screen yet
                depth = 0
            logger.debug("loop event [%s] with %d screen(s) on the stack",
                         kinds, depth)
        self.refresh_usage_line()
        self.refresh_network_line(force=event.final_response is not None)
        # Batch 61. Counted whether or not the renderer draws it: the
        # commit cap withholds a table from its header row with no
        # HOLD_LIMIT to bound it, and a figure that stopped there
        # would go still during the one silence it exists to cover.
        if event.token_delta:
            self._meter.add_output_chars(len(event.token_delta))
        # Batch 118. THINKING IS GENERATED OUTPUT, and counting only the
        # visible answer is why the live figure read `~0 tok/s`: it needs
        # only fewer than two characters per active second to round to
        # zero, and a reasoning model emits minutes of thinking and a
        # sentence of answer. Providers bill it as output tokens too, so
        # the completion line's exact figure already included it while the
        # live estimate did not -- the two instruments disagreed about
        # their own numerator.
        #
        # OUTSIDE the `_show_thinking` branch below, deliberately: the
        # model generated these characters whether or not this app is
        # drawing them, and metering them behind the display switch would
        # make `/thinking off` bring the bug back.
        if event.thinking_delta:
            self._meter.add_output_chars(len(event.thinking_delta))
        self._refresh_meter()

        if event.retract:
            # Batch 113 (TECHNICAL_DEBT 25). The model call that drew
            # everything below the last flush failed in a way that can
            # pass, and is about to be tried again -- so those rows come
            # off before the retry draws its own, and the reader is told
            # why the answer they were reading vanished.
            #
            # NOT through `_end_thinking()`, which every other branch
            # here opens with: that closes the reasoning span first,
            # drawing a delimiter onto entries this is about to delete.
            # `retract_to_mark` clears the open-span flags itself, and
            # the INDICATOR is stopped afterwards on #104's rule -- an
            # undrawable indicator must not kill an event handler.
            transcript.retract_to_mark(event.retract["text"])
            try:
                self._thinking_indicator.stop()
            except NoMatches:
                pass  # nothing mounted to stop; the retraction above already happened
            # The mascot goes back to moving. The deltas paused it, and
            # what follows is several seconds of a backoff wait with
            # nothing arriving -- batch 61's worry about a figure going
            # still during the one silence it exists to cover, one
            # surface over.
            self._raven.resume_animation()

        if event.thinking_delta:
            # §38. Same mascot handling as a token delta -- reasoning is
            # streaming output too, and the redraw loop costs the same.
            self._raven.pause_animation()
            self._raven.state = ravens.THINKING
            if self._show_thinking:
                transcript.thinking_delta(event.thinking_delta)
            else:
                self._thinking_indicator.start()

        if event.token_delta:
            # Pause the mascot while tokens stream: a redraw loop competing
            # with deltas is the one place animation costs responsiveness.
            self._end_thinking()
            self._raven.pause_animation()
            self._raven.state = ravens.THINKING
            transcript.stream_delta(event.token_delta)

        if event.tool_call_start:
            # Batch 118, both halves of the same correction.
            #
            # The CLOCK: a tool running is not the model writing, so the
            # rate's denominator stops here and resumes at `tool_result`.
            # `elapsed` keeps running -- a two-minute tool IS part of how
            # long the turn took, and the transcript line says `took`.
            # Depth-counted inside the meter, because `_dispatch_parallel`
            # can have several outstanding at once.
            #
            # The COUNT: `input` is the arguments the model generated, and
            # they are output tokens the provider bills. They never arrive
            # as a delta -- `StreamToken` carries text, thinking, or the
            # final response, so tool-call JSON lands whole in the last one
            # -- which made generating a large call pure denominator with no
            # numerator. Measured by its serialised length, the same rough
            # instrument `CHARS_PER_TOKEN` already is.
            self._meter.set_tool_running(1, monotonic())
            try:
                self._meter.add_output_chars(
                    len(json.dumps(event.tool_call_start.get("input") or {},
                                   ensure_ascii=False)))
            except (TypeError, ValueError):
                # A tool whose params do not serialise is not a reason to
                # drop an event: the figure is an estimate and this one
                # argument list simply does not get counted.
                pass
            self._end_thinking()
            transcript.flush_stream()
            self._raven.resume_animation()
            name = event.tool_call_start["name"]
            self._raven.state = ravens.state_for_tool(name)
            call_id = event.tool_call_start.get("id")
            if call_id:
                self._tool_names[call_id] = name
            params = event.tool_call_start.get("input")
            if name in DIFFED_TOOLS and call_id:
                # No digest on these two (§41, X4). It showed the first
                # 60 characters of `content`, or of `old_text` and
                # `new_text` -- which is the thing the diff replaces,
                # and printing both would be the truncated payload back
                # again, above a block that says it properly.
                #
                # ARMED ANYWAY SINCE §55 (TR7), and these two are the
                # case that makes TR7's no-exception-list rule earn
                # itself: X4 kept the payload off this line, and the
                # diff that replaced it shows the CHANGE rather than
                # the call -- so the pane is the only place the
                # untruncated `content` can be read, and it is exactly
                # the kind of thing a reader goes looking for.
                self._file_calls[call_id] = (
                    name, params or {}, self._snapshot(params))
                transcript.write_role(
                    "tool", f"▸ {name}", (),
                    (tool_registry.opens(name)[0], str(call_id)))
            else:
                # §42 (RA3): the registry's digest, not param_digest
                # direct -- a tool's declared rationale is prose for
                # the approval prompt and would take sixty of this
                # line's hundred and forty characters, leading it
                # whenever the model emits that key first.
                digest = tool_registry.call_digest(name, params)
                detail = f"  {digest}" if digest else ""
                # Batch 65 (TECHNICAL_DEBT 16). The digest caps a value
                # at sixty characters, which is shorter than most real
                # URLs, so the untruncated values ride alongside for a
                # cut-off span to resolve against. Redacted at the
                # producer, and a value the redactor rewrote is not
                # among them -- see `redacted_values`.
                # §47, widened by §49 (SS14). The call id rides along
                # for a tool that opens a thread or a session of its
                # own, so the line becomes openable once the thing it
                # started exists. The REGISTRY is asked rather than the
                # name compared, for the same reason core/replay.py
                # asks: one declaration, and the live line and the
                # replayed one cannot disagree about which lines are
                # openable.
                kind = tool_registry.opens(name)
                opens = (kind[0], str(call_id)) if kind and call_id else ()
                transcript.write_role(
                    "tool", f"▸ {name}{detail}",
                    tool_registry.call_links(name, params), opens)

        if event.tool_result:
            # Batch 118. The other end of the tool window opened above.
            self._meter.set_tool_running(-1, monotonic())
            result = event.tool_result["result"]
            call_id = event.tool_result.get("id")
            # §47, the second of three sources for `_spawn_threads`.
            # The agent stack pairs a call with its thread while the
            # child RUNS; this is what survives the span closing, and
            # it is the one that catches a child whose span never
            # reached the shell at all. The tool has said the id in
            # its result since §18 -- it was simply never read here.
            if call_id and isinstance(result, dict):
                spawned = result.get("subagent_thread_id")
                if spawned:
                    self._spawn_threads[str(call_id)] = str(spawned)
                # §49 (SS14), the session half of the line above. The
                # start tools have said the id in their result since
                # batch 95 (`_started_result`); this is what reads it.
                started = result.get("session")
                if started:
                    self._session_calls[str(call_id)] = str(started)
            failed = isinstance(result, dict) and "error" in result
            if failed:
                tool_name = self._tool_names.get(call_id) if call_id else None
                # The shared diagnostic composition (batch 144), not
                # `redact_secrets`: a tool's error string is the most
                # likely place in the harness for a credential shape with
                # no vendor prefix to appear, because it is usually the
                # upstream request that failed.
                error_text = redact_diagnostic_text(str(result["error"]))
                if tool_name:
                    transcript.write_role("tool_error", f"  ✗ {tool_name}  {error_text}")
                else:
                    # `tool_error`, not `error` (batch 48). A failed tool
                    # whose call id went missing is still a failed tool,
                    # and `error` is the harness's own voice -- one role
                    # meaning two things is what stops /copy telling the
                    # exchange apart from the narration. §41 X2's weight
                    # rule agrees: plain, not bold.
                    transcript.write_role(
                        "tool_error", f"  ✗ {error_text}")
            # §41 (X4). AT THE RESULT, and only a successful one. A
            # call can still be denied at the permission gate or
            # refused by the tool (old_text not unique, path
            # unwritable), and a diff drawn at tool_call_start would
            # have shown a change that never happened.
            stashed = self._file_calls.pop(call_id, None) if call_id else None
            if stashed and not failed:
                self._write_file_diff(transcript, *stashed)

        if event.notice:
            # ROADMAP_v2 §21's "no silent compaction, ever". Flushed first
            # so the marker lands between messages rather than inside a
            # half-streamed reply. Rendering lives in _render_notice, the
            # one branch the one-shot path (#172) drives too.
            self._end_thinking()
            transcript.flush_stream()
            self._render_notice(event.notice)

        if event.permission_request:
            self._end_thinking()
            # §23: informational only. The modal is opened by the response
            # channel from the worker thread, so this no longer pushes one
            # -- doing both would stack two modals for one question.
            self._raven.resume_animation()
            self._raven.state = ravens.WAITING

        if event.final_response is not None:
            self._end_thinking()
            # Batch 61's third instrument. NOT turn_billed_tokens (a
            # spend meter, which counts the prompt again every step)
            # and NOT turn_new_tokens (a size meter, which adds the
            # input deltas a tool-using turn brings in). Dividing
            # either by a duration yields a number that looks like
            # tok/s and is not.
            #
            # SUMMED, since ROADMAP_v3 §97 (UF1): a turn held open for its
            # background sessions ends with one line, after every wake
            # turn, and each wake turn is a run of its own with its own
            # terminal response. Assigning kept only the LAST wake turn's
            # count, divided by a time that covered them all.
            reported = getattr(
                event.final_response, 'turn_output_tokens', None)
            if reported is not None:
                self._turn_output_tokens = (
                    (self._turn_output_tokens or 0) + reported)
            transcript.flush_stream()
            if event.stop_reason and event.stop_reason != "complete":
                # ROADMAP_v3 §104 (OC7), the CLI's wording.
                transcript.write_system(
                    f"[stopped early: {event.stop_reason}"
                    f"{stop_note(event.stop_reason, getattr(event.final_response, 'ceiling', None), getattr(event.final_response, 'refusal', None))}]")

    def _snapshot(self, params) -> "str | None":
        """What the file holds right now, or None when there is nothing
        usable to diff against (§41, X4/X6).

        Resolved through `file_ops.resolve_path`, the tool's own rule,
        rather than re-derived here -- a second path computation would
        mean a diff of one file beside an edit to another.

        None for every reason a snapshot can fail: no such file (a
        `write` creating one, which is the common case), a directory, one
        past DIFF_SNAPSHOT_MAX_BYTES, an unreadable one. Every one of
        those degrades the block rather than losing it, so none of them is
        worth an error line -- and this runs on the UI thread, where an
        exception escaping would take the app's message pump with it.
        """
        path = (params or {}).get("path")
        if not isinstance(path, str) or not path:
            return None
        try:
            resolved = file_ops.resolve_path(path)
            if not os.path.isfile(resolved):
                return None
            if os.path.getsize(resolved) > DIFF_SNAPSHOT_MAX_BYTES:
                return None
            with open(resolved, encoding="utf-8", errors="replace") as f:
                return f.read()
        except Exception:  # noqa: BLE001 -- see the docstring
            return None

    def _write_file_diff(self, transcript, name: str, params: dict,
                         pre: "str | None") -> None:
        """The diff for one finished `write` or `edit`.

        The post-image is RECONSTRUCTED from the call's own arguments
        rather than read back off disk: `write_run` writes `content`
        verbatim and `edit_run` replaces a span the tool has already
        guaranteed unique, so the reconstruction is exact -- and it cannot
        pick up a change some other process made between the call
        returning and this line running.

        Redaction runs through `redact_output_text`, the same path
        `param_digest` takes: a `write` renders the content the tool put
        on disk, which is tool output by any reading, and `redact_secrets`
        alone catches the vendor tokens but not the three credential
        SHAPES (#167) -- so the narrower function would have made this
        block redact LESS than the digest line it replaces.

        It runs on the WHOLE texts, because the redactor works on whole
        strings and a secret that reached the block would be just as
        readable split across two wrapped rows as on one. And it runs
        AFTER the reconstruction, because doing it first means matching a
        redacted `old_text` inside a separately-redacted file:
        `redact_output_text` sees more context in the file than in the
        argument, so it can match a longer span there (measured:
        `ci:pw@host` is untouched alone and redacted inside
        `https://ci:pw@host`, since the userinfo pattern anchors on `//`),
        the replace finds nothing, and the block comes back empty.

        WHICH LEAVES ONE HONEST GAP, AND IT IS ANNOUNCED. Redacting both
        sides with the same substitution is what stops an unchanged secret
        reading as a spurious edit -- and it also collapses a change that
        was ENTIRELY inside a secret, which is exactly what rotating a
        credential is. The block is empty and the file did change, so a
        line says so. Rendering nothing would be M14's silent cap on the
        one edit a reader is most likely to be checking.
        """
        path = params.get("path") or ""
        if name == "write":
            post = params.get("content")
            if not isinstance(post, str):
                return
            block = diffs.build_block(
                path, redact_output_text(pre) if pre is not None else None,
                redact_output_text(post))
            changed = pre != post
        else:
            old, new = params.get("old_text"), params.get("new_text")
            if not isinstance(old, str) or not isinstance(new, str):
                return
            if pre is None or old not in pre:
                # X6. The snapshot is missing, or it does not contain what
                # the tool replaced -- a file that changed between the
                # call and the result. Reconstructing from it would be a
                # guess presented as a diff, and the arguments are true
                # whatever the file did.
                block = diffs.build_replacement_block(
                    path, redact_output_text(old), redact_output_text(new))
                changed = True
            else:
                # `.replace(old, new)` with no count, matching `edit_run`
                # exactly rather than approximating it. The tool has
                # already refused the call unless `old` appeared once, so
                # the two are the same operation -- and writing the same
                # call is what keeps them the same operation if that
                # guarantee ever moves.
                post = pre.replace(old, new)
                block = diffs.build_block(path, redact_output_text(pre),
                                          redact_output_text(post))
                changed = pre != post
        if block:
            transcript.write_role("diff", block)
        elif changed:
            transcript.write_role(
                "system",
                f"  {path}: the change is entirely inside redacted content")

    # -- quitting (batch 57) -------------------------------------------------
    #
    # ctrl+c used to mean four different things depending on what had
    # focus: it copied in the prompt (and did NOTHING there without a
    # selection), quit outright one `tab` away, and did nothing at all
    # under a modal, which blocks non-priority app bindings. README
    # promised it quit. It now means one thing everywhere, and that one
    # thing takes two presses, so selecting a typed prompt and copying it
    # cannot end the session by accident.

    def check_action(self, action: str, parameters) -> bool | None:
        """Which of the two ctrl+c bindings is live.

        `False`, never `None`, and that is not a style choice.
        `Screen.active_bindings` skips a binding only on `is False`; a
        `None` leaves it in the map marked disabled, and the map is keyed
        by KEY -- so the first ctrl+c binding keeps the slot regardless.
        Under `None` the DISPATCH is still correct (`_check_bindings`
        walks past a refused action to the next binding for the same key)
        and the FOOTER shows the wrong label permanently. Measured, and it
        is why the footer test asserts on the drawn row rather than on the
        binding object, where the bug is invisible.
        """
        if action == "confirm_quit":
            return self._quit_armed
        if action == "arm_quit":
            return not self._quit_armed
        if action in ("recall_previous", "recall_next"):
            # Batch 63, and this is the SAME distinction used the other
            # way round. ctrl+c needs False because a refused binding
            # must give up its slot to the other one on that key. These
            # want None: `active_bindings` KEEPS a None-refused binding,
            # marked disabled, so the footer greys the entry rather than
            # dropping it and reflowing -- while `_check_bindings` still
            # declines the press, so the key is inert on a fresh
            # session. One return value buys both halves.
            return True if self._history else None
        if action == "kill_session":
            # §49 (SS2). None rather than False, for `recall_previous`'s
            # reason: the footer greys the entry instead of dropping it
            # and reflowing, while the press is still declined when
            # nothing is running. This key is what SS2 keeps usable while
            # input is blocked, so it has to stay VISIBLE while blocked --
            # a control that vanishes is one nobody knows to reach for.
            return True if shell_sessions.sessions.live_rows() else None
        if action == "close_thread_view":
            # §47. FALSE when the viewer is closed, and False rather than
            # None for the ctrl+c reason rather than the recall one: this
            # binding has no footer entry to grey out (`show=False`), and
            # what it must not do is sit live-but-inert on a key another
            # widget wants. `PromptInput` binds escape to dismissing the
            # slash panel, and a focused widget wins -- but the prompt is
            # DISABLED while the viewer is open, so nothing is focused
            # there and this is the binding that fires. The two never
            # contend, and this is what makes that true rather than
            # lucky.
            return self._viewing is not None
        if action == "cancel_turn":
            # §61 CN8. FALSE, never None, for close_thread_view's reason
            # one line up and ctrl+c's two above that: `active_bindings`
            # is keyed by KEY and skips a binding only on `is False`, so
            # a None-refused one keeps the slot and the other escape
            # action never fires. This binding has no footer entry to
            # grey out either, so there is nothing on the other side of
            # the trade.
            #
            # Already-cancelled counts as unavailable: the run is
            # winding down and a second press has nothing left to ask
            # for, which also lets escape fall back through to the
            # thread view underneath.
            return self._cancel is not None and not self._cancel.cancelled
        return True

    def action_cancel_turn(self) -> None:
        """escape, while a turn is running: ask it to stop (§61 CN8).

        The line is written HERE rather than when the loop notices,
        because the gap between the two is the whole user-visible cost
        of a cooperative stop: a tool call already running finishes
        first (CN6), and a model call still waiting on its first token
        cannot be reached at all until it arrives. Saying so is what
        makes a slow stop read as a stop rather than as a dead key.

        `cancel()` returning False means someone already asked -- the
        binding refuses in that state, so this is belt and braces for a
        press that raced the refresh rather than a case to report.
        """
        token = self._cancel
        if token is None or not token.cancel("stopped from the keyboard"):
            return
        self._transcript.write_system(
            "— stopping; anything already running finishes first —")
        # The footer and the binding map both read check_action, and
        # this is the moment its answer changes.
        self.refresh_bindings()

    def action_recall_previous(self) -> None:
        """ctrl+up: the prompt before this one."""
        self._recall(-1)

    def action_recall_next(self) -> None:
        """ctrl+down: the prompt after this one, or the draft back."""
        self._recall(1)

    def _recall(self, direction: int) -> None:
        """Put a remembered prompt in the box, cursor at the end.

        The box's CURRENT text is handed to the history, and that is
        what lets an edit survive: a `current` that is not what the
        history last served means the user has typed, so the move starts
        a fresh browse with the edit saved as the draft rather than
        walking past it. See `tui/history.py` for why that beats hooking
        the keystroke.

        Assignment goes through `.value`, so batch 55's `_api_edit` path
        closes the suggestion panel on the way -- which is right:
        recalling `/research --attended` should not open a completion
        list over it. And `load_text` leaves the cursor at the START of
        the document, so the next keystroke would land in FRONT of the
        recalled text; `_complete()` fixes the same thing the same way.

        No `_busy` gate. The box stays editable during a turn on
        purpose, and recall is part of that.
        """
        if self._history is None:
            return
        try:
            prompt = self.query_one("#prompt", PromptInput)
        except NoMatches:                       # a modal is on top (#104)
            return
        move = (self._history.previous if direction < 0
                else self._history.following)
        text = move(prompt.value)
        if text is None:
            # Nothing to go to: an empty history, or a browse already at
            # the oldest entry. The box is left exactly as it was.
            return
        prompt.value = text
        prompt.move_cursor(prompt.document.end)

    def _copy_selection(self) -> bool:
        """Copy the focused widget's selection; True if there was one.

        This is what `priority=True` takes away and has to hand back. Both
        `Input` and `TextArea` bind ctrl+c to `copy`, and a priority app
        binding pre-empts them completely -- measured, the clipboard
        stayed empty. So the app performs the copy itself, and the rule
        the whole gesture rests on is: **ctrl+c copies when there is
        something to copy, and starts a quit when there is not.** A press
        that copies never arms and never quits, armed or not -- so no
        sequence of copies can end the session.
        """
        selection = getattr(self.focused, "selected_text", "")
        if selection:
            self.copy_to_clipboard(selection)
            return True
        # ROADMAP_v3 §103 (SV2). A MOUSE selection -- in a transcript pane,
        # or anywhere else textual lets the reader drag -- is held by the
        # screen, not by the focused widget, so the rule above is asked of
        # it second. Said in a toast rather than a transcript line: a line
        # would scroll a pane the reader is busy selecting in. And SAID,
        # for `/copy`'s reason: OSC 52 cannot be confirmed, so this reports
        # what was sent and names the route that does not depend on it.
        selected = self.screen.get_selected_text()
        if not selected:
            return False
        self.copy_to_clipboard(selected)
        self.notify(f"Sent {len(selected)} chars to the clipboard. If "
                    f"nothing pastes, this terminal is dropping OSC 52 -- "
                    f"shift+drag selects with the terminal itself.",
                    timeout=4)
        return True

    def action_arm_quit(self) -> None:
        """First ctrl+c: say what a second one does, and mean it for
        `QUIT_CONFIRM_S`."""
        if self._copy_selection():
            return
        self._quit_armed = True
        self._quit_timer = self.set_timer(QUIT_CONFIRM_S, self._disarm_quit)
        # Without this the state changes and the footer does not: the
        # Footer recomposes off the screen's bindings signal, which
        # nothing else here raises.
        self.refresh_bindings()

    def action_confirm_quit(self) -> None:
        """Second ctrl+c, inside the window."""
        if self._copy_selection():
            return
        if self._quit_timer is not None:
            self._quit_timer.stop()
            self._quit_timer = None
        self.quit_with_sessions()

    def quit_with_sessions(self) -> None:
        """Quit, asking first when background sessions would be killed
        (§49, SS6).

        The DELIBERATE quit routes only -- the second ctrl+c and `/quit`.
        `exit()` stays unconditional because every other exit funnels
        through it (a config restart, a programmatic close, the message
        pump unwinding), and a modal on that path is a shell that cannot
        be closed. SS6's other half is already done and lives elsewhere:
        main.py's `finally` calls `_close_sessions`, which kills what is
        live and writes a row into each owning thread, and that covers the
        TUI because the app runs inside that try.

        ASKING AGAIN MEANS GOING. If the prompt is already up, a further
        confirm-quit exits rather than stacking a second copy of it --
        ctrl+c twice is how someone insists, and a gesture that answers
        insistence with another dialog is the hang it was meant to avoid.
        """
        if self._quit_asking:
            self.exit()
            return
        rows = shell_sessions.sessions.live_rows()
        if not rows:
            self.exit()
            return
        plural = "" if len(rows) == 1 else "s"
        self._quit_asking = True

        def _decided(confirmed) -> None:
            self._quit_asking = False
            if confirmed:
                self.exit()
                return
            self._visible_transcript.write_system(
                f"Still here. {len(rows)} session{plural} still running.")

        self.push_screen(
            ConfirmScreen(
                "Quit and stop what is running?",
                f"{len(rows)} background session{plural} would be stopped. "
                f"Each one's conversation gets a line saying so, but the "
                f"output is not kept past this process and there is no way "
                f"to re-attach.",
                "Quit"),
            _decided)

    # -- restarting to apply a config change (batch 84) ----------------------

    def _research_is_running(self) -> bool:
        """True while the deep-research worker is alive.

        `_busy` covers a chat turn, a research run and `/compact` alike,
        and the restart treats the first two differently: a turn is worth
        queueing behind, a pipeline run is minutes long and a restart
        queued behind one arrives after the question has scrolled away.
        The worker has been named `research` since §22, which is what makes
        the distinction readable without a second flag to keep in step
        with `_busy`.
        """
        return any(worker.name == "research"
                   and worker.state is WorkerState.RUNNING
                   for worker in self.workers)

    def _fire_pending_restart(self) -> None:
        """The queued restart, once the turn that blocked it has ended.

        BATCH 265. Not while a turn runs: a message sent during the session
        wait starts its turn in `on_turn_finished`, the same pass that
        scheduled this, so by the time it fires another turn may already
        be running. Left queued, it fires when that turn ends -- the
        `_busy` setter schedules it again.
        """
        if self._busy_state:
            return
        key, self._pending_restart = self._pending_restart, None
        if key is None or self._shutting_down:
            return
        self.restart_for_config(key)

    def restart_for_config(self, key: str) -> None:
        """Leave, asking `main.py` to launch again where this left off.

        EXIT WITH A REQUEST rather than replacing the process from in here.
        The MCP servers are subprocesses of this one and the database is
        open; `main.py` closes both in a `finally` that a process replaced
        from inside the UI would never reach. So this hands back a record,
        the ordinary shutdown runs, and the relaunch happens at the top
        level where there is nothing left to leak.
        """
        thread = getattr(self._memory, "thread_id", None)
        self._transcript.write_system(f"Restarting to apply {key}…")
        self.exit(config_edit.RestartRequest(
            key=key,
            thread_id=str(thread) if thread else None,
            # Named only when a FLAG pinned the pair at launch. Without one
            # the remembered choice in tui/preferences.py answers at the
            # next launch exactly as it did at this one, and passing a flag
            # the user never typed would outrank it.
            provider=self.provider_name if self._cli_pinned else None,
            model=self.model if self._cli_pinned else None))

    def _disarm_quit(self) -> None:
        """The window closed with one press in it. The label goes back."""
        # A quit that came from somewhere else (/quit, ctrl+q) can leave
        # this timer pending; refreshing bindings without a screen raises.
        if self._shutting_down:
            return
        self._quit_armed = False
        self._quit_timer = None
        self.refresh_bindings()

    def _release_permission_channel(self) -> None:
        """Unblock a worker parked on permission_channel.get(), denying.

        ARCHITECTURE §4.14 already states the invariant -- every
        permission dismissal path must put a boolean on the channel --
        but listed only the modal's own paths. Exiting is a dismissal
        too, and it was the uncovered one: the worker blocks in
        Queue.get() for up to ATTENDED_APPROVAL_TIMEOUT_S -- 600s, long
        enough that a quit would read as a hang -- Textual cannot
        interrupt a thread blocked there, and it runs thread workers on
        NON-daemon executor threads. (This said "with no timeout", which
        was true when written and stopped being true when _blocking_modal
        acquired one; the conclusion is unchanged, and it is the sentence
        someone would rely on when deciding whether this release is still
        load-bearing -- audit #108.) So quitting with a prompt open left App.run() unable to
        return and the interpreter unable to exit -- a hang, not an error.
        """
        channel = self._permission_channel
        self._permission_channel = None
        if channel is not None:
            channel.put(False)

    def exit(self, *args, **kwargs):
        # Every exit route funnels through here (action_quit, ctrl+c, and
        # any programmatic exit), which is why the release lives here
        # rather than on the quit binding alone.
        if self._busy:
            # #105, D4. Say what quitting does to a run rather than
            # leaving it mysterious: this is a bounded goodbye, and the
            # line tells the user what became of the work.
            #
            # BATCH 145 REWORDED IT, because it was true of one
            # of the two things `_busy` covers. `_research_is_running`'s
            # docstring says `_busy` is a chat turn, a research run or
            # `/compact` alike; only the research path read the flag
            # (`_forwarding` breaks at the next event, #105), and
            # `_consume` was deliberately untouched -- recorded as such in
            # BREAKING_CHANGES. So on a chat turn this sentence asserted
            # an abandonment that did not happen while the worker went on
            # draining the generator, which is up to `max_steps` further
            # model calls and every tool call inside them, dispatched
            # against an app that has gone. A user told the work is
            # abandoned had been told the opposite of what was being done
            # with their API budget.
            #
            # Best-effort (#104's rule), though the case it was written
            # for is gone: `_transcript` is held from on_mount, so
            # quitting from under a modal now WRITES this line rather
            # than skipping it. The guard stays for an app that never
            # mounted, and because an unrenderable goodbye must not block
            # the goodbye.
            try:
                self._transcript.write_system(
                    "[quitting — the active work stops at its next "
                    "boundary; anything already running finishes, and "
                    "what it did is kept.]")
            except NoMatches:
                pass  # the transcript is already gone; quitting goes on without the note
        self._shutting_down = True
        self.stop_connect_wait()
        # BATCH 145. AFTER the flag, so a worker that can see the
        # cancellation can already see the flag -- `_wait_for_sessions`
        # tests the two in that order and the message it posts depends on
        # which it finds.
        #
        # THE TOKEN, not a break in `_consume`'s drain, and the difference
        # is measured. Breaking out of the drain stops it at whatever event
        # is next, and one of those events is `tool_call_start`: D20 has
        # already persisted the assistant turn carrying the `tool_use` and
        # nothing has written the matching `tool_result`, so the thread is
        # left holding M4's broken pairing -- "an HTTP 400 on Anthropic, a
        # hard wire error" on the next resume. Driven on the real
        # generator, three ways: abandoning on `tool_result` orphaned
        # nothing (that is what #42 fixed), abandoning on `tool_call_start`
        # orphaned one, and the cancel token orphaned nothing and ended the
        # turn `cancelled`.
        #
        # It orphans nothing because SS61 already answered this: the token
        # is tested BETWEEN tool groups, and `_finish_cancelled` writes a
        # row for every call it will not run -- "#42's lesson from the
        # other side", in that function's own words. Reusing it is also
        # what makes the line above true for both halves of `_busy`
        # instead of one, and what stops a quit spending money.
        token = self._cancel
        if token is not None:
            token.cancel("quitting")
        self._release_permission_channel()
        return super().exit(*args, **kwargs)

    def _handle_exception(self, error: Exception) -> None:
        """Log an unhandled UI error before Textual reports it (batch 78).

        Textual catches message-handler exceptions internally and reports
        them to the error console only -- `logs/app.log` heard nothing of
        the NoMatches that took the app down over a usage-line repaint,
        and the `textual run --dev` note on the exit screen does not apply
        to an app launched from `main.py`. This flows through the
        redacting formatter like every other record, then delegates: the
        pilot re-raise, the return code and the exit screen are all
        super()'s to keep.

        A failure in the setup gives the app back instead (ROADMAP_v4 §178,
        GI5).
        """
        if self._setup_failed(error):
            return
        logger.critical("Unrecoverable UI error: %s", error, exc_info=error)
        super()._handle_exception(error)

    def _setup_failed(self, error: Exception) -> bool:
        """Close a setup that raised, and say so. False when the error is
        somebody else's.

        A screen that failed while it was built raises again as it mounts,
        and by then the setup is closed: that one is only logged.
        """
        from textual._context import active_message_pump

        from tui.setup_screens import GroupScreen, StepScreen

        at = active_message_pump.get(None)
        late = any(isinstance(node, (StepScreen, GroupScreen))
                   for node in getattr(at, "ancestors_with_self", ()))
        if self.setup is None:
            if late:
                logger.error("The closed setup failed again", exc_info=error)
            return late
        logger.error("The setup failed", exc_info=error)
        try:
            # Or it would open, and fail, at every launch.
            self.setup.finished()
        except Exception:               # noqa: BLE001 -- the log has both
            logger.exception("The failed setup could not be closed")
        self.setup = None
        while isinstance(self.screen, ModalScreen):
            self.pop_screen()
        self._transcript.write_error(
            f"The setup stopped ({type(error).__name__}), and no setting was "
            f"changed. /setup opens it again.")
        return True

    def response_channel(self, honour_run_scope: bool = True):
        """This app's one way of being asked anything (§23 AC1).

        ONE object for the chat turn, an attended research pass, and every
        tool that needs a human -- replacing a bare queue.Queue for chat
        and an ApprovalProvider for research, which were the same exchange
        with two sets of plumbing and could not agree on a question with
        more than two answers.

        honour_run_scope=False for attended research (§25 R11): a mode
        whose purpose is per-call supervision must not let one yes cover
        later calls.
        """
        from core import interaction

        return interaction.ResponseChannel(
            ask=self._ask_blocking, honour_run_scope=honour_run_scope)

    def _ask_blocking(self, request):
        """Route one Request to its modal and BLOCK. Runs on a worker.

        Dispatch by kind lives here rather than in each caller, so a new
        kind is a branch in one method instead of a new field, a new
        parameter, and a new release path -- which is how there came to be
        five of these.
        """
        from core import interaction

        if request.kind == interaction.APPROVAL:
            return self.ask_permission_blocking(
                request.payload.get("tool_name"),
                request.payload.get("params") or {},
                request.notice,
                request.payload.get("rationale"),
                request.payload.get("headline"),
                request.payload.get("asking_agent"),
                request.payload.get("asking_depth") or 0,
                # ROADMAP_v3 §142 (LE3): a file tool's own request_payload.
                warning=bool(request.payload.get("warning")))
        if request.kind == interaction.REVIEW:
            return self.ask_review_blocking(
                request.payload.get("finding") or {},
                request.payload.get("round", 0))
        if request.kind == interaction.CONFIRM:
            return self.ask_confirm_blocking(
                request.payload.get("title", ""),
                request.payload.get("body", ""),
                request.payload.get("confirm_label", "Yes"))
        if request.kind == interaction.SECRET:
            return self.ask_secret_blocking(
                request.payload.get("title", "Enter a secret"),
                request.payload.get("body", ""),
                request.payload.get("confirm_label", "Unlock"))
        if request.kind == interaction.CHOICE:
            return self.ask_choice_blocking(request.payload)
        if request.kind == interaction.QUESTION:
            return self.ask_question_blocking(request.payload)
        if request.kind == interaction.SOURCES:
            return self.ask_sources_blocking(request.payload)
        if request.kind == interaction.SUBAGENT_SIGNOFF:
            return self.ask_signoff_blocking(
                request.payload.get("agent", "this subagent"),
                request.payload.get("candidates") or [],
                # §47. `agent` above is the one about to be SPAWNED;
                # this is the run doing the spawning, and with three
                # children of one turn able to ask at once it is what
                # tells two of these screens apart.
                request.payload.get("asking_agent"),
                request.payload.get("asking_depth") or 0)
        # An unrecognised kind is a bug in whoever built the Request;
        # interaction.decode raises on one, and falling through lets that
        # happen rather than answering a question this app cannot render.
        return None

    def _ask_modal(self, screen, *, on_timeout_line: str, after_line: str,
                   dismiss_with=False, shutdown_default=None,
                   timeout=None, wait_forever: bool = False):
        """Push *screen* from a worker thread via `_blocking_modal`, returning
        *shutdown_default* immediately during teardown and narrating timeouts
        through `_timed_out_ask`."""
        if self._shutting_down:
            return shutdown_default
        extra = ({"timeout": timeout, "wait_forever": wait_forever}
                 if timeout is not None or wait_forever else {})
        return self._blocking_modal(
            screen,
            on_timeout=lambda modal: self._timed_out_ask(
                modal,
                dismiss_with=dismiss_with,
                on_timeout_line=on_timeout_line,
                after_line=after_line),
            **extra)

    def ask_permission_blocking(self, tool_name: str, params: dict,
                                notice, rationale=None,
                                headline=None, asked_by=None,
                                depth=0, warning=False) -> bool:
        """Show the permission modal and BLOCK until answered.

        Called from a worker thread, never the UI thread -- both the chat
        turn and an attended research pass reach it through
        `_ask_blocking`. §23 unified those: the chat path used to push its
        modal from on_loop_event while the worker parked on a queue the
        loop held, which was a second mechanism for one exchange.

        `_release_permission_channel` covers this: quitting with a prompt
        open must not leave a non-daemon worker parked on a Queue.get()
        nothing will ever answer (review f10).
        """
        # THE TEXT GOES TO THE SCREEN AS IT CAME (ROADMAP_v3 §145, TM4).
        # `PermissionScreen` removes the control sequences and reveals the
        # bidi, zero-width and tag characters (TECHNICAL_DEBT 104, batch
        # 160) itself, through its `Shown`, and says how many of each it
        # found; a reveal here first would leave it nothing to count. The
        # CLI's `_approval` does the same through `_Visible`.
        #
        # Deny and keep going on a timeout (R9). Leaving the modal on
        # screen would also leave the user answering a question whose
        # answer no longer goes anywhere.
        return self._ask_modal(
            PermissionScreen(tool_name, params, notice, rationale, headline,
                             asked_by, depth, warning=warning),
            shutdown_default=False,
            on_timeout_line=(
                f"[no answer for {tool_name} — denied; "
                f"the run continues]"),
            after_line=("[answer arrived after the timeout — that call "
                        "was denied; the run continues]"))

    def ask_confirm_blocking(self, title: str, body: str,
                             confirm_label: str = "Yes") -> bool:
        """Show a yes/no and BLOCK until answered (§24).

        Called from the /init worker, and shaped exactly like
        ask_permission_blocking for the same reason: the generator is
        plain synchronous code draining nothing, so no LoopEvent carries
        its question to the UI.

        The SAME `_permission_channel` field, so
        `_release_permission_channel` already covers it -- quitting with
        this modal open must not leave a non-daemon worker parked on a
        Queue nobody will answer. That release puts a bare False, which
        decodes here as "no", which is the safe direction: nothing is
        written.
        """
        return self._ask_modal(
            ConfirmScreen(title, body, confirm_label),
            shutdown_default=False,
            on_timeout_line="[no answer — nothing was written]",
            after_line=("[answer arrived after the timeout — "
                        "nothing was written]"))

    def _blocking_modal(self, screen, *, on_timeout, timeout=None,
                        wait_forever: bool = False):
        """Push `screen` from a worker thread and park until it dismisses.

        THE MECHANICS, ONCE. Four asks did this identically -- make a
        queue, publish it on `_permission_channel` so the shutdown release
        can find it, push from the UI thread, wait with a timeout, clear
        the field. Each copy was a chance to forget the `finally`, and the
        field is what `_release_permission_channel` reaches for when the
        app exits with a modal open.

        Returns the dismissal value RAW, including None on timeout.
        interaction.decode turns anything unusable into that kind's
        declining default, which is why nothing here fabricates an answer.
        """
        channel: queue.Queue = queue.Queue()
        # BATCH 145. EVERYTHING the `finally` undoes is now
        # inside the `try`, and the three statements below were outside
        # it. `call_from_thread` raises -- `RuntimeError("App is not
        # running")` when textual's `_loop` is None, which teardown sets,
        # and again from its same-thread guard -- and when it did, the
        # `finally` was never entered: `_permission_channel` stayed set,
        # so the field stopped meaning "there is an ask outstanding", and
        # `set_blocked(False)` was never called, so the TURN CLOCK STAYED
        # PAUSED for the rest of the session. The clock is the visible
        # half: `tui/meters.py` explains that the two pauses must not
        # overlap, and every later turn's time and `~tok/s` are wrong once
        # the resume is lost -- TECHNICAL_DEBT 9's misreading arriving by a
        # new route, in the batch 61 machinery written to stop it.
        # Measured on the real method: with the marshal raising, the field
        # read LEFT SET and the clock STILL PAUSED; with the fix, cleared
        # and resumed.
        try:
            self._permission_channel = channel
            # BATCH 145. The `_shutting_down` guard is tested by
            # each of the seven CALLERS, and this method -- the one place
            # they all share -- did not test it again after publishing.
            # The release is read-and-clear, so a release that runs while
            # the field is still None puts nothing anywhere, and an ask
            # publishing a moment later parks on a queue with no writer
            # left. The caller-side guards close the SEQUENTIAL re-arm,
            # which is what TECHNICAL_DEBT 5's r1-1 hang was; they leave
            # the window where the re-arm is CONCURRENT with the release.
            #
            # Re-tested HERE, which is after the publication and before
            # the marshal: a flag set before this point means the release
            # has either already happened or is about to find the channel,
            # and either way there is nothing to ask. Declining with None
            # is what the timeout path returns and what `interaction.decode`
            # turns into the kind's declining default, so this adds no new
            # answer. Driven with the window widened on purpose: the
            # subject returned None only when the 2 s timeout expired,
            # where the control returned False in 0.60 s.
            if self._shutting_down:
                return None
            # Batch 61. The turn clock stops while a human is being waited
            # on -- this is their time, not the harness's, and counting it
            # would make a 30-second decision read as a slow model and
            # collapse the throughput figure to nothing. The tick reads the
            # screen stack for the general case; this call is what makes
            # the pause exact when `tui.animations: false` leaves no tick
            # to notice the transition. set_blocked is idempotent, so the
            # two routes are one piece of state.
            #
            # DIRECT, not call_from_thread, because the meter touches no
            # widget: there is nothing to marshal, and a call on the
            # shutdown path should not depend on a pump that may be gone.
            #
            # This said a marshal here "parks the worker forever", as a
            # measurement. Re-taken under textual 8.2.8 (batch 223, #220),
            # it does not: a worker marshalling after the app exits gets
            # its answer at once while the loop runs, and RuntimeError
            # once the loop has closed, and with this very line marshalled
            # test_quitting_during_an_attended_research_prompt_releases_
            # the_worker still passes. Re-take it when the textual pin
            # moves (D22) -- the probe is three cases: on the UI thread,
            # after exit with the loop running, after the loop closes.
            self._meter.set_blocked(True, monotonic())
            self.call_from_thread(
                self.push_screen, screen, lambda answer: channel.put(answer))
            if logger.isEnabledFor(logging.DEBUG):
                # Batch 78. Which question went on screen -- screen type
                # only, never the params it shows or the answer it
                # returns. Paired with the answered/timed-out lines below,
                # this orders the modal against the loop events above.
                logger.debug("modal pushed: %s", type(screen).__name__)
            # ROADMAP_v3 §113 (WT5): the sources question waits as long as
            # `wanted_sources_wait_s` says, and forever at 0. The shutdown
            # release still unblocks it: it puts into this same queue.
            answer = channel.get(timeout=_modal_wait(timeout, wait_forever))
        except queue.Empty:
            # NARRATION IS BEST-EFFORT; THE ANSWER IS NOT. This method's
            # contract is to return the dismissal value raw, and None here
            # is what interaction.decode turns into the kind's declining
            # default. A failure while merely SAYING so must not replace
            # that with an exception, which would travel out through
            # `_ask_blocking` and be logged by interaction.ask as
            # "response channel raised" -- naming this call as the cause
            # of a refusal it did not cause, and masking whatever actually
            # broke. Observed: a crash inside on_log_record_message killed
            # the app, the next call_from_thread failed because of it, and
            # the interaction.py line was the one that surfaced.
            try:
                self.call_from_thread(on_timeout, screen)
            except Exception:  # noqa: BLE001 -- the answer stands regardless
                logger.exception(
                    "Could not narrate the timeout for this request; it is "
                    "still declined.")
            if logger.isEnabledFor(logging.DEBUG):
                logger.debug("modal timed out, declined: %s",
                             type(screen).__name__)
            return None
        finally:
            self._permission_channel = None
            self._meter.set_blocked(False, monotonic())
        if logger.isEnabledFor(logging.DEBUG):
            # The answer CLASS, never the value: notes and ticks stay out
            # of the file, and a shutdown release reads as an answer here
            # by design (a bare False), so this orders but does not judge.
            logger.debug("modal answered: %s", type(screen).__name__)
        return answer

    def ask_choice_blocking(self, payload: dict):
        """Pick one of a set of offered options. Blocks; returns whatever
        the modal dismissed with, RAW.

        §23: this no longer validates. It used to end with
        `answer if answer in PROJECT_KINDS else None`, which was the one
        guard §24 shipped untested -- and the check belongs where the
        options are known to be the ones that were OFFERED, which is
        interaction.decode reading them off the request. This method's job
        is to render and to block.
        """
        screen = ProjectKindScreen(payload.get("proposal"),
                                   payload.get("reason", ""),
                                   payload.get("blank", False))
        # CHOICE's only caller is /init's project-kind picker, so
        # the sentence confirm uses is true here too (#107).
        return self._ask_modal(
            screen,
            on_timeout_line="[no answer — nothing was written]",
            after_line=("[answer arrived after the timeout — "
                        "nothing was written]"))

    def ask_question_blocking(self, payload: dict):
        """Put the model's question to the user (§23 slice 2). Blocks;
        returns the dismissal RAW.

        Raw, like every other ask here: interaction.decode supplies the
        declining default for a timeout and intersects the chosen options
        with the ones that were offered. This method renders and blocks.
        """
        screen = QuestionScreen(
            payload.get("question", ""),
            payload.get("options") or (),
            payload.get("multi_select", False),
            payload.get("allow_text", True),
            # §47. Which run is asking, when it is not the conversation
            # itself. `ask_user` puts these on the payload from the open
            # span, the same source `_obtain_approval` reads.
            payload.get("asking_agent"),
            payload.get("asking_depth") or 0)
        return self._ask_modal(
            screen,
            on_timeout_line=(
                "[no answer — the model was told nobody answered]"),
            after_line=("[answer arrived after the timeout — the model "
                        "was told nobody answered]"))

    def ask_sources_blocking(self, payload: dict):
        """A research run's question about the sources it could not
        read (ROADMAP_v3 §113, WT5). Blocks for `wait_s` seconds, or
        until answered at 0; returns the dismissal RAW."""
        screen = SourcesScreen(
            payload.get("title", "Sources the run could not read"),
            payload.get("body", ""),
            payload.get("choices") or (),
            payload.get("options") or ())
        wait = payload.get("wait_s") or 0
        return self._ask_modal(
            screen, timeout=wait or None, wait_forever=not wait,
            dismiss_with=None,
            on_timeout_line=(
                "[no answer -- the run went on without those sources]"),
            after_line=("[answer arrived after the wait ran out -- the "
                        "run had gone on without those sources]"))

    def ask_signoff_blocking(self, agent: str, candidates: list,
                             asked_by: str = None, depth: int = 0):
        """Which of a subagent's gated tools it may use unprompted (§23
        AC1b). Blocks; returns a set, or None to refuse the spawn.

        Returns the dismissal RAW, including None on timeout, because
        interaction.decode both supplies the declining default and
        intersects the answer with the candidates that were offered.
        """
        return self._ask_modal(
            SubagentSignoffScreen(agent, candidates, asked_by, depth),
            on_timeout_line=(
                f"[no answer for {agent} (subagent sign-off) — "
                f"denied; the spawn was refused]"),
            after_line=("[answer arrived after the timeout — the spawn "
                        "was refused]"))

    def ask_secret_blocking(self, title: str, body: str = "",
                            confirm_label: str = "Unlock"):
        """Show the masked modal and BLOCK until answered (SS59).

        Returns the dismissal RAW -- the string, or None for a cancel, an
        escape, a shutdown release or a timeout. `interaction.decode` turns
        everything that is not a non-empty string into the declining
        default, so a dismissed prompt cannot become an empty passphrase
        and an empty passphrase cannot become an authentication attempt.

        THE TIMEOUT LINE NAMES NO VALUE and neither does anything else on
        this path. Every other `ask_*_blocking` writes a transcript line
        saying what was decided; this one says only that nothing was
        entered, because the decision here IS the value.
        """
        return self._ask_modal(
            SecretScreen(title, body, confirm_label),
            dismiss_with=None,
            on_timeout_line="[no answer — nothing was entered]",
            after_line=("[answer arrived after the timeout — nothing "
                        "was entered]"))

    def ask_review_blocking(self, finding: dict, round_index: int):
        """Show the review modal and BLOCK until answered. §20 V4.

        Called from the /research worker thread, and structured exactly
        like ask_permission_blocking for the same reason: the pipeline
        drains its passes through run_to_completion(), so no LoopEvent
        carries this question to the UI.

        The SAME `_permission_channel` field, so `_release_permission_channel`
        already covers it -- quitting with a review modal open must not
        leave a non-daemon worker parked on a Queue nobody will ever
        answer. That release puts a bare False.

        §23: this method no longer decodes. Every value it can return --
        the modal's tuple, the shutdown release's bare False, the
        timeout's None -- goes back to interaction.decode, which turns
        anything that is not a well-formed (decision, notes) pair into a
        rejection. There used to be a local `_decode_review_answer` here
        AND a second normaliser in review.py, and they disagreed about
        whether a bare "accept" string counted.
        """
        # The timeout returns None rather than a hand-built rejection:
        # interaction.decode turns it into one, the same way it does for
        # the modal and the shutdown-release paths. §23 removed the local
        # decoder this used to call, so there is now genuinely one rule
        # rather than a promise that three paths share one (review f25).
        return self._ask_modal(
            ReviewScreen(finding, round_index, config.MAX_REVIEW_REFINEMENTS),
            dismiss_with=("reject", ""),
            on_timeout_line=(
                "[no answer — correction rejected; the review continues]"),
            after_line=("[answer arrived after the timeout — that "
                        "correction was already rejected; the review "
                        "continues]"))

    def _timed_out_ask(self, screen, *, on_timeout_line: str,
                       after_line: str, dismiss_with) -> None:
        """One timeout callback for all six asks (#107).

        THE MECHANICS, ONCE. There were three of these for six kinds, and
        they disagreed about the same race: _timed_out_review handled
        answered-just-after-the-timeout correctly, _timed_out_permission
        guarded the dismissal but wrote "no answer" outside the guard,
        contradicting a click that landed microseconds late, and
        _timed_out_confirm sat entirely inside the guard, saying nothing
        at all in exactly that case.

        Both branches now exist for every kind, and each kind supplies its
        own truthful sentences -- QUESTION's no-answer line says what
        actually happened (the model was told nobody answered), not what
        confirm's used to claim ("nothing was written"). The lines arrive
        WHOLE rather than as an interpolated subject so review's two
        strings stay byte-identical with what
        test_the_no_answer_line_only_prints_when_there_was_no_answer pins.

        `dismiss_with` carries the same raw value the old callbacks used:
        False for permission/signoff/confirm/choice/question (decode turns
        it into that kind's declining default) and ("reject", "") for
        review. interaction.decode is untouched; this method changes only
        what the human is told.
        """
        # #105's family: after a quit there is nobody listening, and the
        # widgets this writes to may already be gone -- exit() released
        # the channel with a value, so the worker is not parked and the
        # narration would only describe an app that has closed.
        if self._shutting_down:
            return
        # Only say "no answer" when there genuinely was none: if the user
        # clicked between the get() timeout and this callback, the screen
        # is gone and the message would contradict what they just did
        # (review §19-20 f15).
        if screen in self.screen_stack:
            screen.dismiss(dismiss_with)
            self._transcript.write_system(on_timeout_line)
        else:
            # They DID answer, microseconds after the timeout claimed the
            # slot, and their answer went nowhere. Saying nothing leaves
            # them to discover it in the run's summary and conclude the
            # button is broken.
            self._transcript.write_system(after_line)

    def on_turn_finished(self, message: TurnFinished) -> None:
        self._busy = False
        # BATCH 145. The transcript removes terminal control
        # sequences from everything it draws, and this is where that gets
        # said. ONE record per turn, read-and-clear, rather than one per
        # span or one per sequence.
        #
        # HERE rather than in the widget, and that is not a preference:
        # `tui/widgets.py` does no logging deliberately -- `Transcript`'s
        # own contract is that "write* does no logging, so a handler
        # feeding a widget that logs cannot loop here", and
        # `on_log_record_message` routes records straight back into
        # `write_role`. A Transcript that logged while writing would make
        # that sentence false, which is the shape batch 144 spent a whole
        # surface removing. The widget counts; this layer, which knows
        # whose text it was, is the one that speaks.
        #
        # INFO, so it reaches `logs/app.log` at the default level and goes
        # through batch 144's redacting formatter like every other record,
        # and NOT the transcript: `TranscriptLogHandler` is WARNING+, and a
        # model that merely emitted a colour code is not a warning. The
        # text itself says nothing -- the stripped sequence leaves no mark
        # on screen, which is `core/ansi.py`'s locked answer for the pty
        # and the same answer here, so that `_entries`, the screen, `/copy`
        # and the replay stay byte-identical to one another.
        #
        # ONCE PER SESSION, ON SCREEN TOO (#239, the owner's choice). The
        # log alone was "an audit trail for someone already reading the
        # file", and a sequence in a model's text is an anomaly worth
        # knowing about once. A SYSTEM line, not a mark in the text: it
        # cannot be spoofed by a model typing it, since the count comes
        # from the stripper, and the answer's own entry stays untouched.
        stripped = self._transcript.take_stripped_count()
        if stripped:
            logger.info(
                "Removed %d terminal control sequence(s) from this turn's "
                "rendered text.", stripped)
            if not self._strip_said:
                self._strip_said = True
                self._transcript.write_system(
                    "Terminal control sequences were removed from this "
                    "turn's text before it was shown. Said once per "
                    "session; logs/app.log counts them every turn.")
        self._permission_channel = None
        # ROADMAP_v3 §61 (CN9). Same lifetime as the channel above: with
        # no turn to stop, escape goes back to meaning only what it
        # meant before, and check_action says so.
        self._cancel = None
        self._tool_names.clear()
        self._file_calls.clear()
        # §38: close a thinking span before the answer's, so a turn that
        # ends mid-reasoning (a stop condition, an error) still gets its
        # closing delimiter and drops the indicator.
        self._end_thinking()
        # Committing what is left of the span, and nothing else. This used
        # to capture flush_stream()'s return into `_last_response` for
        # /copy -- which never fired, because the terminal `final_response`
        # event in on_loop_event_message has already flushed by the time
        # this runs and a second flush returns "". The entry log is the
        # record now (Transcript.last_answer), so there is no second buffer
        # to keep in step and no flush site that has to remember to.
        self._transcript.flush_stream()
        # Batch 61. AFTER the flush, so the line lands under the
        # answer rather than inside it.
        self._write_turn_time()
        self._raven.resume_animation()
        self._raven.state = ravens.IDLE
        if message.error is not None:
            self._write_failure(message.error)
        # Batch 265 (SS2 as amended). A message the user sent while this
        # turn waited on its sessions gets its turn NOW, as the last thing
        # here: the line under the answer above is the finished turn's, and
        # on the UI thread nothing else can run between this and the turn
        # starting. After a failure too -- the box was cleared when it was
        # taken, so dropping it here would lose what the user wrote. Not on
        # the way out, where nothing will answer it.
        handed = self._take_handed_message()
        if handed is not None and not self._shutting_down:
            self.run_agent_turn(handed)

    def _write_failure(self, error, label: str = "error") -> None:
        """A turn, a one-shot or a research run that failed, on one line.

        A ChatGPT usage limit is written as it stands, so the line LEADS
        with Manage usage (ROADMAP_v3 §83, CG8); the header's Manage usage
        opens the page. ONE helper for the three places a failure lands,
        because a limit can end any of them and three copies of the rule
        would be three chances for one to forget it.
        """
        if isinstance(error, ChatGPTUsageLimit):
            self._transcript.write_error(str(error))
        else:
            self._transcript.write_error(f"[{label}: {error}]")

    def on_pipeline_event_message(self, message: PipelineEventMessage) -> None:
        """Render one PipelineEvent (§22 AC2).

        Reads run.trace nowhere and the database nowhere: everything here
        arrives as an event, which is what makes the view live rather
        than a summary drawn after the fact.
        """
        event = message.event
        panel = self._research_progress

        if event.kind == "pass_start":
            self._raven.state = ravens.THINKING
            self._transcript.write_role("pass", f"→ {system_prompts.pass_label(event.pass_id)}")
            panel.pass_started(event.pass_id)
        elif event.kind == "pass_complete" and event.ok is False:
            # E14/#115. The row resolves as FAILED -- the whole point of
            # this event, so a skipped ensemble candidate stops showing
            # as running forever beside a transcript that says it was
            # dropped. NO transcript line here: the trace_line naming
            # the cause arrives beside it, and printing again would say
            # everything twice. Panel only, per the batch's display
            # contract.
            panel.pass_completed(event.pass_id, ok=False)
        elif event.kind == "pass_complete":
            self._transcript.write_role("pass_done", f"← {system_prompts.pass_label(event.pass_id)}")
            panel.pass_completed(event.pass_id, ok=True)
        elif event.kind == "stage":
            # §26. No arrow: a zero-LLM stage is over by the time it is
            # announced, and an arrow would promise something starting.
            self._transcript.write_role("pass_done", f"· {system_prompts.pass_label(event.pass_id)}")
            panel.stage_completed(event.pass_id)
        elif event.kind == "tool_call":
            # §26, the thing §22 P2 made invisible. Indented under its
            # pass, so a run reads as a tree rather than a flat log.
            # pipeline_tool, not tool: it renders identically (the widget
            # aliases the style) and copies identically (still
            # CONVERSATION), but must not open the turn's label the way a
            # chat tool call now can -- the run's label belongs to the
            # report (§43 RM1).
            detail = f"  {event.text}" if event.text else ""
            self._transcript.write_role(
                "pipeline_tool", f"  ▸ {event.tool}{detail}")
            panel.tool_called(event.pass_id)
        elif event.kind == "tool_result":
            # Only failures. A line per successful call doubles the volume
            # to say what the absence of an error line already says.
            if not event.ok:
                self._transcript.write_role(
                    "tool_error", f"  ✗ {event.tool}  {event.text}")
        elif event.kind == "pass_activity":
            # Panel only. This is a running total that changes constantly;
            # in an append-only transcript it would be a column of
            # near-identical lines.
            #
            # §108 (PW1): thinking too, as its own figure.
            panel.activity(event.pass_id, event.chars,
                           getattr(event, "thinking", None))
        elif event.kind == "trace_line":
            # Same format the end-of-run dump used, so a run reads the
            # same whether you watched it or scrolled back to it.
            self._transcript.write_system(f"  {event.text}")
        elif event.kind == "claim_extracted":
            # §26: kept for the claims view, so /claims says something
            # useful while the run is still going rather than only after.
            self._live_claims.setdefault(
                event.claim_id, {"id": event.claim_id, "text": event.text})
            panel.claim_extracted()
        elif event.kind == "claim_tiered":
            self._live_claims.setdefault(
                event.claim_id, {"id": event.claim_id})["confidence_tier"] = event.tier
            panel.claim_tiered(event.claim_id, event.tier)
        elif event.kind == "retry":
            claim = self._live_claims.setdefault(
                event.claim_id, {"id": event.claim_id})
            claim["retry_count"] = event.attempt
            panel.retried()
        elif event.kind == "run_started":
            # §98. Kept for _write_resume_hint, and not drawn: a completed
            # run prints its id at the end, and a failed one in the hint.
            self._research_run_id = event.text
        elif event.kind == "study_cell":
            # ROADMAP_v3 §115 (ME3). The next cell of a study is a run of
            # its own, so the panel starts again; the trace line after this
            # says which case and arm.
            panel.start_run()
        elif event.kind == "usage":
            # §108 (PW5). Panel only: the trace line each pass ended with
            # has said the same in the transcript.
            panel.usage(event.usage)
        if event.kind in ("pass_start", "pass_complete", "stage"):
            # §108. A pass starting or ending starts or stops the clock.
            self._sync_sidebar_timer()

    def on_study_finished(self, message: StudyFinished) -> None:
        """ROADMAP_v3 §115 (ME3). The study's record keeps every finished
        cell however this ends, so each ending says how to go on."""
        from core.reasoning import study

        self._busy = False
        self._write_turn_time()
        self._raven.state = ravens.IDLE
        self._research_progress.run_ended()
        self._sync_sidebar_timer()
        again = message.command
        judged = message.action == "judge"
        if message.abandoned:
            kept = "Answers graded" if judged else "Finished cells"
            self._transcript.write_system(
                f"[study stopped -- quit requested. {kept} are kept; "
                f"{again} goes on.]")
        elif isinstance(message.error, study.StudyError):
            self._transcript.write_error(f"[study: {message.error}]")
        elif message.error is not None:
            self._write_failure(message.error, "study stopped")
            self._transcript.write_system(
                f"Answers graded are kept, and the rest go on with: {again}"
                if judged else
                "Finished cells are kept, and a stopped pipeline cell resumes "
                f"where it stopped: {again}")
        elif judged:
            self._transcript.write_system(
                "[study: the judge has graded what it could -- /research "
                f"--study results {_quoted(message.case_file)} shows its "
                "grades beside a person's.]")
        else:
            self._transcript.write_system(
                "[study: its cells have run as far as they can -- /research "
                f"--study status {_quoted(message.case_file)} says what is "
                "left.]")

    def on_research_finished(self, message: ResearchFinished) -> None:
        self._busy = False
        self._write_turn_time()
        self._raven.state = ravens.IDLE
        # ROADMAP_v3 §108. A run that failed or was abandoned left the pass
        # it was in unresolved, and a row whose clock goes on counting
        # describes a run that is over. A completed run has none left.
        # UNGUARDED, as the raven above is: the handler runs on a mounted
        # app, where the panel is held rather than queried. (A guard here
        # was a fourth try/except/pass in this file, which the bandit count
        # check refuses.)
        self._research_progress.run_ended()
        self._sync_sidebar_timer()
        if getattr(message, "abandoned", False):
            # #105. A deliberate quit is not a pipeline failure: say what
            # actually happened to the run. §22's wording -- abandoned,
            # checkpoints kept, record left 'running' -- is the honest
            # summary of the state the record is in.
            self._transcript.write_system(
                "[run abandoned — quit requested. Checkpoints so far are "
                "kept; the run's record stays 'running' rather than "
                "claiming completion.]")
            self._write_resume_hint()
            return
        if message.error is not None:
            from core.reasoning.resume import ResumeRefused
            if isinstance(message.error, ResumeRefused):
                # §98. Nothing ran, so this is not "pipeline failed".
                self._transcript.write_error(
                    f"[cannot resume: {message.error}]")
                return
            self._write_failure(message.error, "pipeline failed")
            self._write_resume_hint()
            return
        run = message.run
        self._last_run = run
        # §22: the trace is NOT re-printed here. Every line already
        # arrived as a trace_line event and was written as it happened;
        # dumping run.trace again would print the whole run twice.
        # §110 (AD2): the annotated draft under report_style: draft-first,
        # the one function the CLI and /copy report also read.
        from core.reasoning.annotated_draft import shown_report
        self._transcript.write_answer(shown_report(run))
        if run.claims:
            # §26. The report is a synthesis; the claims are what it was
            # synthesised from, with the tiers and grounding that decided
            # how much of it to believe. Advertised rather than dumped --
            # a dozen claims with full metadata would bury the report
            # directly beneath it.
            self._transcript.write_system(
                f"{len(run.claims)} claim(s) — /claims or ctrl+l to expand")
        if run.subagent_reviews:
            accepted = sum(1 for d in run.subagent_reviews
                           if d.get("decision") == "accept")
            record = ("full record in 07_review.json"
                      if message.artifacts_ok
                      else "artifact write FAILED — no 07_review.json")
            self._transcript.write_system(
                f"[review: {len(run.subagent_reviews)} finding(s), "
                f"{accepted} applied — {record}]")
        if run.run_id:
            self._transcript.write_system(f"[run id: {run.run_id}]")

    def _write_resume_hint(self) -> None:
        """How to pick up a run that failed or was abandoned (ROADMAP_v3
        §98), once its id is known -- the run_started event carries it, and
        the exception that ended the run does not."""
        run_id = getattr(self, "_research_run_id", None)
        if run_id:
            self._transcript.write_system(
                f"Completed passes are kept. /research --resume "
                f"{str(run_id)[:8]} picks the run up where it stopped.")

    def on_worker_state_changed(self, event: Worker.StateChanged) -> None:
        """§16 AC3. Required alongside exit_on_error=False: without a handler the
        exception is available on the worker and reported nowhere."""
        if event.worker.state is WorkerState.ERROR:
            # Batch 78. The toast is transient; the traceback is the part
            # worth keeping, and no other site logs it -- on_turn_finished
            # renders message.error into the transcript but never records
            # it, so logging here (the one handler every run_worker shares)
            # is the single site, not a second copy beside that render.
                    logger.error(
            "Worker %r failed: %s",
            event.worker.name,
            event.worker.error,
            exc_info=event.worker.error,
            extra={
                "already_shown": event.worker.name
                in self._WORKERS_THAT_PRINT_THEIR_OWN_FAILURE
            },
        )
            self.notify(f"Turn failed: {event.worker.error}", severity="error")

    # -- actions -------------------------------------------------------------

    def action_pick_thread(self) -> None:
        # Swapping self.memory mid-turn leaves the worker running _run()
        # against the OLD memory: its response and tool results persist
        # into the abandoned thread while rendering under the new one, so
        # transcript and stored history diverge. Plain chat, /research and
        # /grill-me all enforce this guard already.
        if self.refuse_if_occupied("read another run"):
            return
        # #104. Every storage read from here down runs on the UI THREAD,
        # inside a screen-dismiss callback, so an uncaught exception does
        # not fail the command -- it reaches the message pump and takes
        # the app down, losing the session. `main._print_replay` has
        # carried this rule since §27 ("the thread is loaded and usable
        # whether or not it can be drawn") and unit 13's mutation batch
        # pins it; the TUI is the shell where the consequence is worse and
        # it was the shell without the guard.
        #
        # Reachable without anything being wrong with the data: app.db is
        # one SQLite file and nothing stops a CLI research run and a TUI
        # session sharing it, so `database is locked` on a read needs no
        # corruption at all.
        try:
            threads = storage.list_threads(limit=PICKER_THREAD_LIMIT)
        except Exception as e:                              # noqa: BLE001
            self._transcript.write_error(f"Could not list threads: {e}")
            return

        # #30/#32. The cap is real, so it says so (M14's rule): a picker
        # that silently shows 200 of 400 reads as complete. Older
        # conversations stay reachable by id -- /resume takes any id, and
        # this note names it rather than leaving the boundary invisible.
        note = ""
        if len(threads) == PICKER_THREAD_LIMIT:
            note = (f"Showing the {PICKER_THREAD_LIMIT} most recently active. "
                    f"Use /resume <thread-id> for older conversations.")

        def chosen(thread_id) -> None:
            if thread_id is None:
                return
            resolved = thread_id if isinstance(thread_id, UUID) else UUID(str(thread_id))
            self.switch_to_thread(resolved)

        self.push_screen(ThreadPickerScreen(threads, note), chosen)

    def _reset_thread_state(self) -> None:
        """Clear every per-thread field and refresh per-thread panels.

        Shared by `switch_to_thread` and `/new` so neither can leave stale
        state (banner, todos, last research run/claims/panel, per-turn maps,
        spawn/session click tables) pointing at the conversation being left.
        """
        self.refresh_goal_banner()
        self.refresh_todo_panel()
        self._last_run = None
        self._live_claims = {}
        self._research_progress.clear_for_thread()
        self._tool_names.clear()
        self._file_calls.clear()
        self._spawn_threads.clear()
        self._session_calls.clear()

    def switch_to_thread(self, thread_id: UUID) -> None:
        """Open `thread_id` in this session: load, reset per-thread state,
        replay. ONE site for the whole move (the picker's chosen() and
        /resume both land here, and since ROADMAP_v3 §101 a --thread
        launch too), because every step below exists to keep the two
        halves of a switch -- teardown and rebuild -- from being
        separated by a failure. A second copy of this sequence would have
        to re-learn each comment the hard way."""
        resolved = thread_id if isinstance(thread_id, UUID) else UUID(str(thread_id))
        if self.refuse_if_occupied("switch threads"):
            return
        # BEFORE anything is torn down, deliberately. A failure here means
        # the switch does not happen at all and the session continues on
        # the thread it was already on -- which is only true while this
        # read stays above the reset below.
        try:
            memory = ConversationMemory(thread_id=resolved)
        except Exception as e:                                  # noqa: BLE001
            self._transcript.write_error(
                f"Could not open thread {resolved}: {e}")
            return
        self.memory = memory
        self._reset_thread_state()
        # §47. A trail pointing into the thread the session just left is
        # worse than no trail, and the pane underneath it would be
        # showing a run belonging to a conversation that is no longer
        # open.
        self.close_thread_view()
        # CLEAR, then replay. Swapping memory without clearing left the
        # previous conversation on screen beneath the new thread's id --
        # bug 1's worst half, since a blank panel is merely unhelpful
        # while a stale one is wrong.
        self._transcript.reset()
        self._transcript.write_system(f"Resumed thread {resolved}.")
        # The DISPLAY half, and it is contained rather than fatal --
        # §27's rule, which main.py has and this did not. The thread
        # is already loaded and usable at this point; a replay that
        # raises would turn a cosmetic problem into "resuming is
        # broken", and it raises AFTER the reset above, so the app
        # died having just cleared the screen and written "Resumed
        # thread <uuid>."
        #
        # Read after the reset, not before: a failure here leaves an
        # empty transcript plus an error, which is honest. Reading
        # first would leave the PREVIOUS thread's transcript on screen
        # under the new thread's id, and a stale panel is wrong where
        # a blank one is merely unhelpful.
        try:
            entries = replay_entries(resolved)
        except Exception as e:                                  # noqa: BLE001
            self._transcript.write_error(
                f"Could not replay this thread: {e}. The thread is "
                f"open and usable — only its history could not be "
                f"drawn.")
            return
        # §47. BEFORE the paint, because the paint arms the lines and
        # the arming is what a click resolves against. Contained: a
        # thread whose children cannot be read still replays, with its
        # spawn lines simply not openable.
        self._learn_spawn_threads(resolved)
        self._paint_entries(self._transcript, entries)
        if entries:
            noun = "entry" if len(entries) == 1 else "entries"
            self._transcript.write_system(
                f"— end of {len(entries)} replayed {noun} —")
        else:
            self._transcript.write_system("This thread has no messages yet.")

    def _learn_spawn_threads(self, thread_id) -> None:
        """Pair this thread's spawn calls with the runs they made (§47).

        ONE query for the whole conversation rather than one per line:
        a resumed thread resolves every `▸ spawn_subagent` it draws,
        and asking per line would be a query per row of a screen.

        This is the third source for `_spawn_threads`, and the only one
        that works after a restart -- the other two are a live span and
        a live tool result, neither of which happened in this process.
        It is why slice 1 put the parent link in a column.
        """
        try:
            children = storage.child_threads(thread_id)
        except Exception:                                   # noqa: BLE001
            logger.exception("Could not read this thread's spawned runs.")
            return
        for child in children:
            call_id = child.get("parent_call_id")
            if call_id:
                self._spawn_threads[str(call_id)] = str(child["id"])

    def _paint_entries(self, transcript, entries) -> None:
        """Draw replayed entries into `transcript` (§27 T5).

        ONE loop for the two callers -- a resume, and §47's read-only
        view -- because what a stored thread LOOKS like is a policy
        decision, and §26's L2 spent a decision on there being one
        translation site for it. Two copies would be free to disagree
        about the thinking rule below, which is exactly the divergence
        that rule exists to close.

        Takes the target rather than reaching for `self._transcript`,
        which is what makes it reusable at all.
        """
        for role, text, links, opens in entries:
            if role == "user":
                transcript.write_user(text)
            elif role == "assistant":
                transcript.write_answer(text)
            elif role == "thinking":
                # §44. Skipped rather than dimmed when the setting is off:
                # /thinking is about whether reasoning is shown at all, and
                # a replay that showed what a live turn had hidden would be
                # the same conversation rendered two ways -- which is the
                # defect that commit exists to remove, arriving through the
                # other door.
                #
                # write_role, not a new method: Transcript._render_entry
                # has known the "thinking" role since §38 and already draws
                # the bar block and opens §43's turn label above it, so a
                # replayed span and a streamed one go through one renderer.
                if self._show_thinking:
                    transcript.write_role(role, text)
            else:
                transcript.write_role(role, text, links, opens)

    def action_show_claims(self) -> None:
        self.show_claims("")

    def show_claims(self, run_id: str = "") -> None:
        """Open the claims view (§26), for this session's run or a stored
        one. Shared by /claims and the ctrl+l binding so the two cannot
        drift into showing different things."""
        if run_id:
            claims, title, partial = self._stored_claims(run_id)
            if claims is None:
                return
        elif self._last_run is not None:
            claims = [vars(c) for c in self._last_run.claims]
            title = f"Claims — run {self._last_run.run_id}"
            partial = False
        elif self._live_claims:
            # Mid-run. Only id, text and tier have been broadcast so far,
            # which is thin but is genuinely more than nothing when the
            # question is "what has it found so far".
            claims = list(self._live_claims.values())
            title = "Claims — run in progress"
            partial = True
        else:
            self._transcript.write_system(
                "No research run in this session yet. /research <query> "
                "starts one, or /claims <run id> opens a stored run.")
            return
        self.push_screen(ClaimsScreen(claims, title, partial))

    def _stored_claims(self, run_id: str):
        """(claims, title, partial) for a persisted run, or (None, ...)
        after reporting why not."""
        from core.reasoning.pipeline_storage import load_pipeline_run

        try:
            record = load_pipeline_run(UUID(str(run_id)))
        except ValueError as e:
            # Covers both a malformed UUID and a run id that is not in the
            # database; load_pipeline_run raises ValueError for the latter
            # by its own documented convention.
            self._transcript.write_error(f"/claims: {e}")
            return None, "", False
        except Exception as e:                              # noqa: BLE001
            # #104, one command along and the same shape: catching only
            # ValueError meant a STORAGE-level failure -- a locked
            # database, an unreadable row -- reached the message pump and
            # took the app down, from a read-only command whose worst
            # honest outcome is "I could not show you that run".
            self._transcript.write_error(f"/claims: could not load run: {e}")
            return None, "", False
        return (record["claims"],
                f"Claims — run {run_id} ({record['status']})",
                record["status"] == "running")


# ---------------------------------------------------------------------------
# ---- Built-in slash commands ----------------------------------------------
# ---------------------------------------------------------------------------
# Registered here rather than matched inside the app so §19's /skill, §18's
# /agent, and §21's /compact register the same way.

def _cmd_help(app: VenastineApp, args: str) -> None:
    app._transcript.write_system("Commands:")
    for command in commands.all():
        usage = f" {command.usage}" if command.usage else ""
        # `all()` is canonical, so an alias has exactly one place to be
        # named: on the row of the command it belongs to (batch 57).
        also = (f" (also {', '.join('/' + a for a in command.aliases)})"
                if command.aliases else "")
        app._transcript.write_system(
            f"  /{command.name}{usage} — {command.summary}{also}")
    # ROADMAP_v3 §103 (SV3). What stood here said "Text selection is not
    # supported by this Textual version", written at textual 1.0.0 (§26).
    # The pin has had screen-level selection since 8.2.8 and the transcript
    # implements it now; shift+drag stays worth naming, because some
    # readers want the terminal's own selection and most terminals give it
    # past the app's mouse capture.
    app._transcript.write_system(
        "Drag over the transcript to select text and press ctrl+c to copy "
        "it. Hold shift while dragging to select with the terminal itself "
        "instead. /copy sends a whole answer or the conversation.")


def _cmd_theme(app: VenastineApp, args: str) -> None:
    if not args:
        app._transcript.write_system(
            f"Current theme: {app.theme}. Available: {', '.join(themes.THEME_NAMES)}"
        )
        # #14's discoverability note. With standalone tinted themes this
        # is truer than ever: /theme is not a border tweak.
        app._transcript.write_system(
            "Themes restyle panels, transcript roles, and code blocks."
        )
        return
    if args not in themes.THEME_NAMES:
        app._transcript.write_error(
            f"Unknown theme {args!r}. Available: {', '.join(themes.THEME_NAMES)}"
        )
        return
    app.theme = args
    # §26. RichLog stores rendered segments, not source, so everything
    # already on screen keeps the OLD palette unless it is replayed --
    # which would leave the session split between two colour schemes at
    # the exact line this command was typed.
    app._transcript.rerender()
    # #183. The sidebar's Rich-styled widgets are in the same boat as the
    # transcript -- resolved per draw, invisible to tcss -- so they get
    # the same treatment instead of keeping the old palette until their
    # next event happened to fire.
    app.restyle_sidebar()
    app._transcript.write_system(f"Theme set to {args}.")
    # Only on a write that actually landed. The save happened up at
    # `app.theme = args`, which fires watch_theme synchronously, so the
    # answer is already in; a failure WARNED there and reaches the
    # transcript through TranscriptLogHandler. Saying nothing here is
    # therefore neither silent nor a duplicate, and claiming a save that
    # did not happen is the one thing this must not do. The theme itself
    # applies either way.
    if app._theme_remembered:
        app._transcript.write_system("Remembered for the next launch.")


def _cmd_model(app: VenastineApp, args: str) -> None:
    """Switch provider and/or model for the rest of the session.

    `/model <name>` keeps the current provider; `/model <PROVIDER> <name>`
    switches both. Bare `/model` reports where things stand.

    REMEMBERED for the next launch, and still not written back to
    settings.json (§43, RM3). That file is the one config file where a
    trusted project tier beats the user tier (D29) -- a session quietly
    rewriting it is a decision, not a convenience -- and the project copy
    is inside D17's trust content hash, so writing default_model there
    would re-trigger the trust prompt at the next launch. The pair goes
    into the user-tier store /theme already uses, BESIDE that file. See
    _startup_model for what brings it back and what outranks it.

    The switch takes effect on the NEXT turn: run_agent_turn and
    _cmd_research both read app.model / app.provider_name when they
    start, so a turn already in flight keeps the model it began with.
    That is also why this refuses while busy -- swapping underneath a
    running worker would leave the transcript claiming one model and the
    thread recording another.
    """
    import credentials

    if not args:
        app._transcript.write_system(
            f"Provider: {app.provider_name} | model: {app.model}")
        app._transcript.write_system(
            "Providers with a key: "
            f"{model_connect.configured_providers(credentials.load_provider_data())}")
        app._transcript.write_system(model_connect.MODEL_USAGE)
        return

    if app.refuse_if_occupied("change the model"):
        return

    # What may be switched to is core/connect.py's to say, for both shells
    # (§89): the usage, the plan's two refusals, its missing entry and an
    # unknown provider.
    provider, model, providers, error = model_connect.model_switch(
        args, app.provider_name)
    if error:
        app._transcript.write_error(error)
        return

    app.provider_name = provider
    app.model = model
    app._provider_origin = "session /model"
    app._model_origin = "session /model"
    # §43 (RM3). The banner's marker describes the LAUNCH -- "this pair
    # came back from the store rather than from a config file". A pair
    # chosen a moment ago in this session is not that, whatever the
    # store now holds, so /new after a switch says the pair plainly.
    app._model_restored = False
    app.refresh_status()
    app._transcript.write_system(f"Now using {provider} | {model}.")

    # §21's session overrides are per-model numbers, and a window tuned
    # for one model feeds the summarizer's truncation gate on the next.
    # Cleared rather than carried, and SAID rather than dropped quietly --
    # the same call the effort revalidation below makes, for the same
    # reason. Switching back does not restore them: that is the point of
    # clearing here rather than relying on the (provider, model) binding
    # alone, which would make them reappear.
    from core import session as _session

    dropped = _session.clear()
    if dropped:
        app._transcript.write_system(
            f"Session {' and '.join(dropped)} override(s) cleared by the "
            f"switch — set them again if this model wants them.")

    # WARN, don't refuse, on a missing key. An OpenAI-compatible endpoint
    # running locally legitimately takes no key, so refusing would block a
    # real configuration -- but every call to a hosted provider will fail
    # auth, and finding that out one turn later is the worse trade. The
    # ChatGPT plan has no key at all and is asked about its sign-in
    # instead (§83, batch 189).
    import credentials

    missing = credentials.missing_credential_message(
        provider, providers[provider])
    if missing:
        app._transcript.write_error(missing)

    # An active agent may name its own model/provider (§18), and those win
    # in run_agent_turn. Without this the switch is a silent no-op for as
    # long as that agent is active -- the failure shape this project keeps
    # producing.
    note = model_connect.agent_pin_note(app.active_agent, app.provider_name,
                                        app.model)
    if note:
        app._transcript.write_system(note)

    # §43 (RM3). Remembered for the next launch, in the user-tier store
    # BESIDE settings.json -- never in it. Written here rather than in a
    # watcher (the theme's route, which exists because ctrl+p's command
    # palette sets App.theme directly): this command is the only thing
    # that changes the session's pair, so there is no second route to
    # miss.
    #
    # The confirmation is printed only on a write that landed, matching
    # /theme: a failure WARNED inside remember_model and reaches the
    # transcript through TranscriptLogHandler, and claiming a save that
    # did not happen is the one thing this must not do. The switch
    # itself applies either way.
    if _remember_model(app, provider, model):
        app._transcript.write_system("Remembered for the next launch.")

    # Effort is per-model: a level the old model accepted may be rejected
    # outright by the new one, and every turn would then fail with a
    # provider 400. Same check the mount path runs on a persisted level.
    if app.effort:
        app.start_effort_lookup(None, validate_only=True)


def _remember_model(app: VenastineApp, provider: str, model: str) -> bool:
    """Keep the pair just chosen, by `/model` or by the setup, for the next
    launch, with what settings.json names now: an edit there re-asserts it."""
    return preferences.remember_model(
        provider, model, app._settings.get("default_provider"),
        app._settings.get("default_model"))


def _cmd_effort(app: VenastineApp, args: str) -> None:
    """Switch reasoning effort, offering only levels this model accepts.

    The level set comes from effort_levels_for_model(), which QUERIES the
    Anthropic Models API and falls back to a static table elsewhere -- so a
    newly released Anthropic model needs no entry anywhere in this repo.
    The query runs in a worker (see start_effort_lookup); the answer comes
    back as an EffortLevelsReady message, so the UI stays live while a
    slow or unreachable Models API is waited on.
    """
    app.start_effort_lookup(args)


def _inspect_research_run(app: VenastineApp, option: str, args: list[str]) -> None:
    from core.reasoning import run_variance

    if option == "--settings":
        if len(args) != 1:
            app._transcript.write_error("Usage: /research --settings <run-id>")
            return
        def inspect() -> str:
            return run_variance.settings_report(args[0])
    elif option == "--sweep":
        # ROADMAP_v3 §115 (ME2): no model and no embedder, so nothing to
        # confirm and nothing that occupies the session.
        from core.reasoning import constant_sweep

        def inspect() -> str:
            return constant_sweep.sweep(args or None)
    elif option == "--models":
        # ROADMAP_v3 §116 (QA2): the run store read, nothing sent, and no
        # run id to take -- the table is every run on this machine.
        if args:
            app._transcript.write_error("Usage: /research --models")
            return
        from core.reasoning import model_table

        def inspect() -> str:
            return model_table.table()
    else:
        same_config = "--same-config" in args
        run_ids = [arg for arg in args if arg != "--same-config"]
        similarity = run_variance.MIN_COSINE
        if "--min-similarity" in run_ids:
            index = run_ids.index("--min-similarity")
            try:
                similarity = float(run_ids[index + 1])
            except (IndexError, ValueError):
                app._transcript.write_error("--min-similarity takes a number from 0 to 1.")
                return
            del run_ids[index:index + 2]

        def inspect() -> str:
            return run_variance.compare(run_ids, same_config=same_config,
                                        min_similarity=similarity,
                                        confirm_embedding=lambda body: app.ask_confirm_blocking(
                                            "Send claims to the embedder?", body, "Send"))

    compares = option == "--compare"
    def work() -> None:
        try:
            report = inspect()
        except run_variance.ComparisonError as exc:
            app.call_from_thread(app._transcript.write_error, run_variance.redact_claim_data(str(exc)))
        else:
            app.call_from_thread(app._transcript.write_system, report)
        finally:
            if compares:
                app.call_from_thread(setattr, app, "_busy", False)

    if compares:
        app._busy = True
    app.run_worker(work, thread=True, exit_on_error=False, name="inspect-research-run")


def _cmd_research(app: VenastineApp, args: str) -> None:
    """Run the deep-research pipeline on a query, off the UI thread.

    LIVE, not coarse. _start_research ITERATES
    stream_deep_research_pipeline() and forwards each PipelineEvent, so
    pass boundaries, trace lines, claim tiers and retry rounds arrive as
    they happen. The worker keeps the app responsive and the raven
    animating.

    This docstring described the pre-§22 world in the present tense until
    audit #108 -- "coarse by construction ... the trace and report land
    when it returns" -- while _start_research 190 lines below said the
    opposite and explained why: draining would still work, but the DRAINER
    is exactly what throws every intermediate event away, which is what
    made this view coarse for two sections. (The synchronous wrapper that
    sentence named is retired; run_pipeline_to_completion is the drainer.)

    §25: --grant [names] takes the same values as the CLI flag and goes
    through the same parser, so the two shells cannot offer different
    sets. Bare --grant opens the picker.

    ROADMAP_v3 §98: `--resume [run-id]` in the query's place picks a failed
    or abandoned run up where it stopped; bare, it opens the picker. It
    comes LAST, after the other flags, which a resume takes too -- a grant
    is never stored (R12), so a resumed run is authorised afresh.
    """
    parts = args.split()
    if _asks_for_help(args):
        _research_help(app)
        return
    if parts and parts[0] == "--study":
        _research_study(app, args.strip()[len("--study"):])
        return
    if parts and parts[0] in ("--compare", "--settings", "--sweep", "--models"):
        if parts[0] == "--compare" and app.refuse_if_occupied("compare research runs"):
            return
        _inspect_research_run(app, parts[0], parts[1:])
        return

    from core.reasoning.authorization import (
        GrantSpecError,
        candidates,
        parse_grant_spec,
    )

    unattended_flag, args = _split_flag(args, "--unattended")
    scout, args = _split_flag(args, "--scout")
    attended, review, grant_spec, query = _split_research_flags(args)
    resume = _split_resume(query)
    if unattended_flag and attended:
        app._transcript.write_error(
            "/research: --attended asks about every gated call and "
            "--unattended asks nothing; choose one.")
        return
    if scout and resume is not None:
        app._transcript.write_error(
            "/research: --scout starts a new run; a resumed run goes on in "
            "the mode it was started in.")
        return
    # ROADMAP_v3 §113 (WT2), read by _start_research as the others are.
    app._research_scout = scout
    # ROADMAP_v3 §113. An explicit --attended outranks a persisted
    # unattended; otherwise unattended, from wherever, turns asking off.
    unattended = (not attended) and _research_unattended(
        app, unattended_flag)
    if not attended and not unattended:
        attended = (app._settings.get("research", {}).get("approval_mode")
                    or config.RESEARCH_APPROVAL_MODE) == "attended"
    app._research_unattended = unattended
    if review is None:
        persisted = app._settings.get("research", {}).get("subagent_review")
        review = bool(persisted) if persisted is not None \
            else bool(config.SUBAGENT_REVIEW)
    app._research_attended = attended
    app._research_review = review
    if not query:
        app._transcript.write_error(research_usage())
        return
    if app.refuse_if_occupied("start a research run"):
        return
    if resume is not None and resume is not RESUME_PICKER:
        from core.reasoning.resume import ResumeRefused, find_run
        try:
            resume = find_run(resume)
        except ResumeRefused as e:
            app._transcript.write_error(f"/research --resume: {e}.")
            return

    def launch(authorization) -> None:
        """Start the run, or, for a bare --resume, ask which run first."""
        if resume is None:
            _start_research(app, query, authorization)
        elif resume is RESUME_PICKER:
            _pick_run_to_resume(app, authorization)
        else:
            _start_research(app, None, authorization, resume=resume)

    offered = candidates()
    if grant_spec is GRANT_PICKER:
        if not offered:
            # #106. TWO independent axes (§25): a grant set, possibly
            # empty, and an ApprovalProvider, possibly absent. Passing
            # None collapses them -- §25 documents None as the pre-§25
            # status quo, "no grants, nobody to ask, every gated tool
            # hidden from every pass" -- so adding --grant to an
            # --attended run turned attended OFF.
            #
            # _authorization_for already returns None when attended is
            # off, so the no-flags case is unchanged, and the sibling
            # path below has always done exactly this.
            #
            # R13 made this branch the DEFAULT rather than a corner: with
            # every built-in either ungated, param-dependent or excluded
            # by policy, candidates() is empty until an MCP server
            # connects. What was config-dependent is now what happens on
            # a fresh clone.
            app._transcript.write_system(NOTHING_TO_GRANT)
            launch(_authorization_for(app, set()))
            return

        def _picked(selected) -> None:
            # None means the user cancelled the RUN; an empty set means
            # "run, granting nothing". Two different answers.
            if selected is None:
                app._transcript.write_system("Research cancelled.")
                return
            launch(_authorization_for(app, selected))

        app.push_screen(GrantPickerScreen(offered), _picked)
        return

    granted = set()
    if grant_spec is not None:
        try:
            granted = parse_grant_spec(grant_spec, offered)
        except GrantSpecError as e:
            app._transcript.write_error(f"/research --grant: {e}")
            return
    launch(_authorization_for(app, granted))


#: ROADMAP_v3 §98. A bare `/research --resume`: open the picker rather than
#: resume a named run. GRANT_PICKER's shape, for the same reason.
RESUME_PICKER = object()


def _split_resume(query: str):
    """`--resume [run-id]` at the front of what is left once the leading
    flags are taken: None when the query is not a resume, RESUME_PICKER
    for a bare one, else the id as typed (ROADMAP_v3 §98). A separate step
    rather than a fifth value from _split_research_flags, whose four are
    unpacked by name at its call sites and in the suite."""
    head, _sep, rest = (query or "").strip().partition(" ")
    if head != "--resume":
        return None
    return rest.strip() or RESUME_PICKER


def _pick_run_to_resume(app: VenastineApp, authorization) -> None:
    """The picker behind a bare `/research --resume` (ROADMAP_v3 §98).

    The read runs on the UI thread, in a command handler, so a failure is
    written rather than raised -- `action_pick_thread`'s rule (#104), and
    for its reason: app.db is shared with any CLI run, so `database is
    locked` needs nothing to be wrong."""
    from core.reasoning.resume import resumable_runs
    try:
        runs = resumable_runs()
    except Exception as e:  # noqa: BLE001 -- see the docstring
        app._transcript.write_error(f"Could not list research runs: {e}")
        return

    def chosen(run_id) -> None:
        if run_id is None:
            app._transcript.write_system("Resume cancelled.")
            return
        _start_research(app, None, authorization, resume=run_id)

    app.push_screen(ResumeRunPickerScreen(runs), chosen)


def _authorization_for(app: VenastineApp, granted: set):
    """A RunAuthorization for this run, or None when there is no
    authorization of any kind (the pre-§25 status quo)."""
    from core.approval import GrantBudget

    provider = None
    if getattr(app, "_research_attended", False):
        # honour_run_scope=False (R11): a mode whose purpose is per-call
        # supervision must not let one yes cover later calls.
        provider = app.response_channel(honour_run_scope=False)
        app._transcript.write_system(
            "Attended: every approval-gated call will be asked about as it "
            f"happens; {config.ATTENDED_APPROVAL_TIMEOUT_S}s with no answer "
            "denies that call and the run continues.")
    if not granted:
        return RunAuthorization(provider=provider) if provider else None
    app._transcript.write_system(
        f"Authorised for this run only: {', '.join(sorted(granted))}. "
        f"Ceiling {config.MAX_GRANTED_TOOL_CALLS} granted calls; every use "
        f"is recorded in granted_calls.json.")
    return RunAuthorization(
        granted_tools=set(granted),
        provider=provider,
        budget=GrantBudget(config.MAX_GRANTED_TOOL_CALLS),
    )



def _modal_wait(timeout, wait_forever: bool):
    """How long `_blocking_modal` parks for an answer: None (until
    answered) for the sources question at `wanted_sources_wait_s: 0`,
    else its own wait, else the approval timeout every other ask has
    always had (ROADMAP_v3 §113, WT5)."""
    if wait_forever:
        return None
    return timeout or config.ATTENDED_APPROVAL_TIMEOUT_S


#: The leading /research flags, every one: the splitters below walk the
#: same run of tokens, so a flag written before or after another is found.
_RESEARCH_FLAGS = ("--attended", "--unattended", "--review", "--no-review",
                   "--grant", "--grant-tools", "--scout")


def research_usage() -> str:
    """`/research`'s usage line, from the command registry, so `/help`, the
    error for a bare `/research` and `/research --help` say one thing."""
    from core.commands import lookup

    return f"Usage: /research {lookup('research').usage}"


def _asks_for_help(args: str) -> bool:
    """Whether `--help` or `-h` is among the leading /research flags
    (ROADMAP_v3 §116). Before this, either one ended the flags and began
    the question, so `/research --help` started a run on "--help"
    (measured). Leading tokens only, as for every flag here:
    `/research what does -h do` stays a question."""
    from core.reasoning.question_guide import HELP_FLAGS

    for token in (args or "").split():
        if token in HELP_FLAGS:
            return True
        if token.split("=", 1)[0] not in _RESEARCH_FLAGS:
            return False
    return False


def _research_help(app) -> None:
    """The usage line and the question guide in brief; no run starts."""
    from core.reasoning.question_guide import short_lines

    app._transcript.write_system(research_usage())
    for line in short_lines():
        app._transcript.write_system(line)


def _split_flag(args: str, flag: str):
    """(present, args with `flag` removed): one bare flag found anywhere in
    the run of leading /research flags (ROADMAP_v3 §113).

    Its own splitter rather than another value from _split_research_flags,
    whose four are a contract the suite pins. It walks the same run of
    leading flags, so `--grant --scout q` and `--scout --grant q` are one
    request, and `/research what does --scout do` stays a question about
    the flag."""
    tokens = (args or "").strip().split(" ")
    kept, present = [], False
    index = 0
    while index < len(tokens):
        head = tokens[index]
        name = head.split("=", 1)[0]
        if head == flag:
            present = True
        elif name in _RESEARCH_FLAGS:
            kept.append(head)
        else:
            break
        index += 1
    return present, " ".join(kept + tokens[index:]).strip()



def _research_unattended(app, flag: bool) -> bool:
    """The flag, else settings.json `research.unattended`, else config.yaml."""
    if flag:
        return True
    persisted = app._settings.get("research", {}).get("unattended")
    if persisted is not None:
        return bool(persisted)
    return bool(config.RESEARCH_UNATTENDED)


def _split_research_flags(args: str):
    """Strip leading /research flags off the query.

    Returns (attended, review, grant_spec, query), where grant_spec is
    None (absent), GRANT_PICKER (bare flag), or the raw comma-separated
    string, and review is None (defer to settings) / True / False.

    A LOOP over leading tokens, so --grant and --attended compose in
    either written order -- R10 makes the combination the useful case, and
    handling one flag then the other in a fixed sequence left
    `--grant --attended q` with "--attended q" as the research question.

    Leading tokens only. `/research what does --grant do` stays a research
    question about the flag; treating it as an invocation would silently
    swallow the query. --grant-tools= is accepted as an alias for --grant=
    because that is the CLI's spelling for the same thing (the CLI needs
    two flag names because argparse would eat the query as an optional
    value; here the value is attached with =, so both names can mean one
    thing and muscle memory from either shell works).
    """
    text = (args or "").strip()
    attended = False
    review = None
    grant_spec = None
    while text:
        head, _sep, rest = text.partition(" ")
        if head == "--attended":
            attended = True
        elif head == "--review":
            review = True
        elif head == "--no-review":
            review = False
        elif head in ("--grant", "--grant-tools"):
            grant_spec = GRANT_PICKER
        elif head.startswith("--grant=") or head.startswith("--grant-tools="):
            grant_spec = head.split("=", 1)[1]
        else:
            break
        text = rest.strip()
    return attended, review, grant_spec, text


def _review_consent_for(app: VenastineApp):
    """A ResponseChannel backed by the review modal, or None when the
    review is off. §20 V4/V6, §23 AC1.

    A separate channel object from the approval one even though both route
    into `_ask_blocking`: §20 keeps "may this edit be applied?" apart from
    "may this call proceed?" because /research --review without --attended
    is a legitimate combination, and one shared object would make it
    unexpressible. §23 unified the mechanism, not the two parameters.
    """
    if not getattr(app, "_research_review", False):
        return None
    if getattr(app, "_research_unattended", False):
        # ROADMAP_v3 §113: nothing in an unattended run asks. The review
        # still runs and records its findings; none is applied (V6).
        app._transcript.write_system(
            "Review: unattended, so its findings are recorded and none "
            "is applied.")
        return None
    app._transcript.write_system(
        "Review: after the pipeline finishes, a reviewer checks its claims "
        "and report. Each proposed correction is yours to accept, reject or "
        f"refine; {config.ATTENDED_APPROVAL_TIMEOUT_S}s with no answer "
        "rejects that one and the review continues.")
    return app.response_channel()


def _forwarding(app: "VenastineApp", events, outcome: dict):
    """Post every PipelineEvent to the UI thread, then pass it on.

    A pass-through rather than a consumption loop, so the run's terminal
    event still reaches run_pipeline_to_completion() and the worker keeps
    receiving a finished PipelineRun. Forwarding and draining in two
    separate loops would mean either buffering the whole run before
    rendering any of it, or reimplementing the drainer here.

    #105: when the app is shutting down, stop at the NEXT event rather
    than draining the remaining twenty minutes of pipeline. `outcome`
    records the abandonment for work(), which cannot otherwise
    distinguish this early StopIteration from a bug; closing the
    generator HERE makes the §22 semantics deterministic -- GeneratorExit
    at the current yield, so the record stays status='running' with every
    checkpoint it took, neither complete nor failed.
    """
    for event in events:
        if app._shutting_down:
            outcome["abandoned"] = True
            events.close()
            return
        app.post_message(PipelineEventMessage(event))
        yield event


def _study_arguments(text: str) -> tuple:
    """([action, case-file, ...], held_out, sample) from what follows
    `/research --study` (ROADMAP_v3 §115, ME3). A path in double quotes is
    one argument, so a folder with a space in its name can be named; no
    backslash is special, so a Windows path is typed as it is. `sample` is
    None without `--sample`, and 0, which is refused, when what follows it
    is not a whole number."""
    words, held_out, sample = [], False, None
    given = iter([quoted or bare for quoted, bare in
                  re.findall(r'"([^"]*)"|(\S+)', text)])
    for word in given:
        name, _equals, value = word.partition("=")
        if word == "--held-out":
            held_out = True
        elif name == "--sample":
            value = value or next(given, "")
            sample = int(value) if value.isdecimal() else 0
        else:
            words.append(word)
    return words, held_out, sample


def _quoted(path) -> str:
    """A path as `/research --study` takes it back."""
    text = str(path)
    return f'"{text}"' if any(c.isspace() for c in text) else text


def _study_command(action: str, case_file, held_out: bool = False) -> str:
    """The command that runs a study's `action`, as it is typed."""
    return (f"/research --study {action} {_quoted(case_file)}"
            + (" --held-out" if held_out else ""))


def _research_study(app: VenastineApp, text: str) -> None:
    """`/research --study <action> <case-file> ...` (ROADMAP_v3 §115, ME3).
    `run` runs the study's cells as research runs and `judge` has a model
    grade their answers; the other four read and write its record off the UI
    thread and send nothing."""
    from core.reasoning import study

    usage = ("Usage: /research --study "
             + " | ".join(f"{name} {' '.join(args)}"
                          for name, args in study.ACTIONS.items())
             + " [--held-out with judge, packet or results]"
               " [--sample N with packet]")
    if hosted.is_shared():
        app._transcript.write_error(
            "Studies are off in this shared demo: a study reads a case file "
            "and writes its record on this machine. They work in a local "
            "install and in a private single-user deployment.")
        return
    words, held_out, sample = _study_arguments(text)
    if not words or words[0] not in study.ACTIONS \
            or len(words) - 1 != len(study.ACTIONS[words[0]]):
        app._transcript.write_error(usage)
        return
    problem = study.wrong_options(words[0], held_out, sample)
    if problem:
        app._transcript.write_error(problem)
        return
    if words[0] in study.SENDS:
        if app.refuse_if_occupied("run a study" if words[0] == "run"
                                  else "grade a study"):
            return
        try:
            st = study.load(words[1])
        except study.StudyError as e:
            app._transcript.write_error(f"[study: {e}]")
            return
        _start_study(app, st, words[1], words[0], held_out)
        return

    def work() -> None:
        try:
            report = study.act(words, held_out=held_out, sample=sample)
        except study.StudyError as e:
            app.call_from_thread(app._transcript.write_error, f"[study: {e}]")
        else:
            app.call_from_thread(app._transcript.write_system, report)

    app.run_worker(work, thread=True, exit_on_error=False, name="study-record")


def _start_study(app: VenastineApp, st, case_file: str, action: str = "run",
                 held_out: bool = False) -> None:
    """Run every cell of `st` not yet complete, or have its judge grade the
    answers (ROADMAP_v3 §115, ME18), drawn as research runs are: each cell's
    events reach the panel and the transcript through `_forwarding`, and
    quitting stops at the next event, leaving a pipeline cell's run resumable
    as §22 leaves any run."""
    app._busy = True
    app._research_run_id = None
    app._transcript.write_user(_study_command(action, case_file, held_out))
    app._transcript.write_system(
        f"Running study {st.name}: every cell not yet complete, each case's "
        "pipeline first. This takes a long while." if action == "run" else
        f"Grading study {st.name}: every answer its judge has not graded, one "
        "call each.")
    app._raven.state = ravens.THINKING
    app._research_progress.start_run()

    def work() -> None:
        from core.reasoning import study, study_judge, study_run

        def finished(**how) -> StudyFinished:
            return StudyFinished(case_file, action=action, held_out=held_out, **how)

        activity = getattr(app, "_activity", None)
        try:
            events = (
                study_judge.run(st, held_out=held_out, activity=activity)
                if action == "judge" else study_run.run(
                    st, provider_name=app.provider_name, model=app.model,
                    effort=app.effort,
                    ensemble_mode=app._settings.get("ensemble_mode"),
                    ensemble_n=app._settings.get("ensemble_n"),
                    activity=activity))
            outcome = {}
            for _event in _forwarding(app, events, outcome):
                pass
            app.post_message(finished(abandoned=bool(outcome.get("abandoned"))))
        except study.StudyError as refused:
            # An answer about the study's record (a question changed since
            # its cells ran), not a worker failure: reported once, as
            # §98's refused resume is, and not re-raised to be logged and
            # toasted again.
            app.post_message(finished(error=refused))
        except BaseException as e:  # noqa: BLE001 -- reported, then re-raised
            app.post_message(finished(error=e))
            raise

    app.run_worker(work, thread=True, exit_on_error=False, name="study")


def _start_research(app: VenastineApp, query, authorization,
                    resume=None) -> None:
    """Kick off the worker. Split from _cmd_research because the picker
    path resolves asynchronously and lands here from a callback.

    `resume` (ROADMAP_v3 §98) is the id of a run to pick up instead of
    starting `query`, which is then None. The id is kept on the app from
    here, and from the run's run_started event, so a failure can say how
    to resume."""
    app._busy = True
    app._research_run_id = str(resume) if resume is not None else None
    # ROADMAP_v3 §113 (WT2). getattr, as for unattended below: the picker
    # path and a stub app in the suite reach here without the command.
    scout = resume is None and bool(getattr(app, "_research_scout", False))
    if resume is not None:
        app._transcript.write_user(f"/research --resume {resume}")
        app._transcript.write_system(
            "Resuming the run where it stopped; completed passes are not "
            "run again.")
    elif scout:
        app._transcript.write_user(f"/research --scout {query}")
        app._transcript.write_system(
            "Scouting: Pass 0 and Pass 1, then the list of sources the "
            "draft could not read.")
    else:
        app._transcript.write_user(f"/research {query}")
        app._transcript.write_system("Running the ten-pass pipeline. This takes a while.")
    app._raven.state = ravens.THINKING
    app._research_progress.start_run()
    review_on = bool(getattr(app, "_research_review", False))
    consent = _review_consent_for(app)
    unattended = bool(getattr(app, "_research_unattended", False))

    def work() -> None:
        from core.reasoning.orchestrator import (
            run_pipeline_to_completion,
            stream_deep_research_pipeline,
        )
        from core.reasoning.output_writer import write_run_artifacts
        from core.reasoning.resume import ResumeRefused
        error = None
        try:
            # §22: ITERATED, not drained. A drainer would
            # still work and would still return the same run -- it is the
            # drainer applied to this generator -- but the drainer is
            # exactly what throws every intermediate event away, which is
            # what made this view coarse for two sections.
            events = stream_deep_research_pipeline(
                user_query=query,
                model=app.model,
                provider_name=app.provider_name,
                ensemble_mode=app._settings.get("ensemble_mode"),
                ensemble_n=app._settings.get("ensemble_n"),
                authorization=authorization,
                review=consent,
                subagent_review=review_on,
                # ROADMAP_v3 §113 (WT5): the run's own question about the
                # sources it could not read, through the same channel.
                ask=None if unattended else app.response_channel(),
                unattended=unattended,
                scout=scout,
                # §47. The sink, so the ten passes and the reviewer
                # draw in the panel and can be opened while they run.
                # `getattr`, matching every other span call site: a
                # stub app in the suite has no sink.
                activity=getattr(app, "_activity", None),
                # #139. The pipeline runs at the effort the session shows
                # in the status bar -- captured HERE, so a mid-run /effort
                # affects the next run, exactly like model/provider.
                effort=app.effort,
                resume=resume,
            )
            outcome = {}
            run = None
            try:
                run = run_pipeline_to_completion(
                    _forwarding(app, events, outcome))
            except ResumeRefused as refused:
                # §98. Refused before anything changed: reported as what it
                # is, and NOT re-raised -- it is an answer, not a worker
                # failure, and re-raising would log and toast it again.
                app.post_message(ResearchFinished(None, refused))
                return
            except RuntimeError:
                if not outcome.get("abandoned"):
                    raise
                # #105. The user quit; _forwarding stopped at its next
                # event and closed the generator, so the drainer saw no
                # terminal event -- §22's abandoned run, recorded
                # honestly as status='running'. NOT an error.
            if outcome.get("abandoned"):
                app.post_message(ResearchFinished(None, None,
                                                  abandoned=True))
                return
            # §20 V9. write_run_artifacts had ONE production call site
            # (main.py), so a TUI research run produced no /output/<run_id>/
            # at all -- the shipped consequence of leaving a post-pipeline
            # stage to whichever shell remembers it. Best-effort, matching
            # the CLI: a disk failure must not discard a completed run --
            # but the outcome rides on the message so the summary cannot
            # assert a record that was never written (review r4-3).
            artifacts_ok = True
            try:
                write_run_artifacts(run)
            except Exception:
                logger.exception("Could not write artifacts")
                artifacts_ok = False
            app.post_message(ResearchFinished(run, None, artifacts_ok))
        except BaseException as e:  # noqa: BLE001 — reported, then re-raised
            error = e
            app.post_message(ResearchFinished(None, e))
        if error is not None:
            raise error

    app.run_worker(work, thread=True, exit_on_error=False, name="research")


def _cmd_threads(app: VenastineApp, args: str) -> None:
    app.action_pick_thread()


def _cmd_kill(app: VenastineApp, args: str) -> None:
    """Stop a background session (§49, SS2).

    NOT behind `refuse_if_occupied`, and it is the one command that must
    not be: SS2 keeps a kill usable precisely while sessions are blocking
    everything else. A funnel that refused this would refuse the only way
    out of the block it enforces.

    With an id, it kills that one; bare, it opens the same picker ctrl+b
    does. Both routes land on `_kill_session`, so the wait-off-the-UI-
    thread rule holds however the user got here.
    """
    named = args.strip()
    if not named:
        app.action_kill_session()
        return
    row = shell_sessions.sessions.row(named)
    if row is None:
        app._visible_transcript.write_error(
            f"No session {named}. /kill on its own lists what is running.")
        return
    if row.state not in shell_sessions.LIVE_STATES:
        # SAID rather than ignored, for on_spawn_selected's reason: a
        # deliberate kill that produces silence reads as broken.
        app._visible_transcript.write_system(
            f"Session {named} already finished ({row.state}).")
        return
    app._kill_session(row.id)


def _cmd_resume(app: VenastineApp, args: str) -> None:
    """#30/#32's other half. The picker caps at PICKER_THREAD_LIMIT, so
    "older conversations stay reachable" needs a by-id path in THIS shell
    -- the CLI has --thread <uuid> and the TUI had nothing. Goes through
    switch_to_thread, so a /resume gets exactly the load-reset-replay
    sequence, guards and all, that the picker's chosen() gets."""
    text = args.strip()
    if not text:
        app._transcript.write_error(
            "Usage: /resume <thread-id>. /threads lists recent ones.")
        return
    try:
        resolved = UUID(text)
    except ValueError:
        app._transcript.write_error(
            f"{text!r} is not a thread id (expected a uuid).")
        return
    app.switch_to_thread(resolved)


def _cmd_new(app: VenastineApp, args: str) -> None:
    """Start a fresh thread and REDRAW the window (§43, RM2).

    This used to swap the memory and write one line, leaving the
    previous conversation on screen under it -- two conversations
    concatenated, separated by a sentence, with only the second of them
    in the model's context. `switch_to_thread` had already solved
    exactly this for a resume ("CLEAR, then replay", §27 bug 1) and
    /new had none of it: not the transcript, and not the per-thread
    state beside it, so /copy all and /claims went on answering for the
    thread the session had left.

    The refusal stays FIRST. Nothing is cleared on a turn that is still
    running, so a refused /new leaves the session exactly as it was.

    What deliberately survives is the session: the active agent, the
    active skills (K5 -- a skill is a working mode, not a property of
    the thread), the effort level, the theme, and the provider/model a
    /model switch chose. That is why the banner is reprinted rather
    than remembered from mount: it states the pair the NEXT turn will
    use, which after a switch is not the pair the app launched with.
    The /ref attachments are thread state and leave with the thread.
    """
    if app.refuse_if_occupied("start a new thread"):
        return
    # None, not a fresh ConversationMemory: /new followed by /new should
    # not leave two empty threads behind. The next turn creates it.
    app.memory = None
    app._reset_thread_state()
    app._transcript.reset()
    app._write_session_banner()
    app._transcript.write_system("Started a new thread.")


def _parse_token_count(text: str):
    """(tokens, error). Accepts 40000, 40k, 1m -- case-insensitively.

    ONE parser for both commands, because two spellings of "how many
    tokens" is exactly how `/window 200k` and `/trigger 200000` end up
    meaning different things. Rejects anything it does not fully
    understand rather than salvaging a prefix: `/trigger 40kb` is a typo,
    and reading it as 40k would set a number the user did not ask for and
    then report success.
    """
    raw = text.strip().lower()
    if not raw:
        return None, "needs a number of tokens, e.g. 200000, 200k or 1m."
    multiplier = 1
    if raw[-1] in ("k", "m"):
        multiplier = 1_000 if raw[-1] == "k" else 1_000_000
        raw = raw[:-1]
    try:
        value = float(raw) if "." in raw else int(raw)
    except ValueError:
        return None, f"needs a number of tokens, got {text.strip()!r}."
    tokens = int(value * multiplier)
    if tokens < 1:
        return None, f"needs a positive number of tokens, got {tokens}."
    return tokens, None


def _k(n: int) -> str:
    """Token counts the way the usage line writes them."""
    if n >= 1_000_000 and n % 100_000 == 0:
        return f"{n / 1_000_000:g}m"
    if n >= 1_000 and n % 100 == 0:
        return f"{n / 1_000:g}k"
    return f"{n:,}"


def _cmd_window(app: VenastineApp, args: str) -> None:
    """Say what this model's context window really is, and remember it.

    REMEMBERED AND BOUND TO THIS (provider, model), since batch 44. It is
    written to core/model_windows.py's user-tier store and survives a
    /model switch and a restart, because a context window is a FACT about
    a deployment rather than a preference about a session -- and a fact
    re-entered every launch is one nobody enters. Every pair is kept, so
    switching between two models does not ask again about either. A run on
    any other model -- an agent that pins its own (§18), a critic-routed
    pass (§11) -- uses that model's own window rather than this number.

    WHAT IT MOVES, and this is more than it used to be: the chat
    compaction trigger, which batch 44 made a fraction of this number
    rather than a flat 40k; the research-pass backstop (context_limit -
    COMPACTION_PIPELINE_BACKSTOP_TOKENS); and the summarizer's one-call
    input budget. /trigger still overrides the first of those directly.
    """
    from core import model_windows

    if not args:
        _report_override(app, "window")
        return
    if args.strip().lower() in ("off", "clear", "auto"):
        outcome = model_windows.forget_window(app.provider_name, app.model)
        if outcome == "removed":
            app._transcript.write_system(
                f"Remembered context window cleared for "
                f"{app.provider_name} | {app.model}.")
        elif outcome == "absent":
            app._transcript.write_system(
                "No remembered context window was set for this model.")
        else:
            # The WARNING inside forget_window has already reached the
            # transcript through TranscriptLogHandler; saying "cleared"
            # here would contradict a file the user can go and read.
            app._transcript.write_error(
                "The remembered context window could not be cleared.")
        return

    tokens, error = _parse_token_count(args)
    if error:
        app._transcript.write_error(f"/window {error}")
        return

    # Refused rather than warned: at or below the backstop margin,
    # compact_at clamps to its floor of 1 and every evaluation of a
    # research pass compacts. That is not a window anyone means to set.
    if tokens <= config.COMPACTION_PIPELINE_BACKSTOP_TOKENS:
        app._transcript.write_error(
            f"/window must exceed the pipeline backstop margin "
            f"({config.COMPACTION_PIPELINE_BACKSTOP_TOKENS:,}), or a research "
            f"pass would compact on every step. Got {tokens:,}.")
        return

    saved = model_windows.remember_window(
        app.provider_name, app.model, tokens)
    app._transcript.write_system(
        f"Context window {_k(tokens)} for {app.provider_name} | "
        f"{app.model}.")

    # WARN, never refuse, above what the provider reports. Raising it is
    # the best reason to have this command -- a gateway or a self-hosted
    # endpoint can report its own default rather than the deployment's
    # real window -- so refusing would block precisely the case it exists
    # for. The risk is named in the same terms config.yaml uses for the qwen
    # entry: erring high means a hard context-limit error mid-run.
    reported = _reported_window(app)
    if reported and tokens > reported:
        app._transcript.write_error(
            f"{app.provider_name} reports {reported:,} for this model. Above "
            f"the real window a run can fail with a hard context-limit error "
            f"mid-pass rather than compacting.")

    # Claimed only on a write that landed, matching /theme and /model: a
    # failure has already WARNED inside remember_window and reached the
    # transcript through TranscriptLogHandler, so the command must not
    # also announce something it did not do.
    if saved:
        app._transcript.write_system(
            "Remembered for this model. /window off restores the derived "
            "value.")


def _cmd_classifier(app: VenastineApp, args: str) -> None:
    """ROADMAP_v3 §56 (JV19): the shell's decision model -- its settings
    and held verdicts, `test <command>` to see a verdict without running
    anything, `clear` to ask it again. The text is
    `core.decision_classifier`'s, which the CLI prints too; `test` is a
    network call, so it runs in a worker."""
    from core import decision_classifier

    word, _, rest = args.strip().partition(" ")
    if word != "test":
        for line in decision_classifier.command_lines(args):
            app._transcript.write_system(line)
        return
    command = rest.strip()
    if not command:
        app._transcript.write_system(decision_classifier.USAGE)
        return

    def show(lines: list) -> None:
        for line in lines:
            app._transcript.write_system(line)

    def work() -> None:
        try:
            lines = decision_classifier.test_lines(command)
        except Exception as exc:  # noqa: BLE001 - reported to the user
            lines = [f"/classifier test failed: {exc}"]
        app.call_from_thread(show, lines)

    app.run_worker(work, thread=True, exit_on_error=False,
                   name="classifier-test")


def _plugin_confirm_on_the_ui_thread(title: str, body: str) -> bool:
    """A `/plugin` command run on the UI thread has no modal to ask with:
    `ask_confirm_blocking` there would wait on the thread that draws it.
    Only `install` and `key` ask today, and both are in
    `plugin_commands._WORKER`, so they run in a worker. A command that starts asking without joining it
    fails here by name, where `lambda: False` refused it silently (batch
    273, from the outside review of the plugin pull request)."""
    raise RuntimeError(
        f"/plugin asked {title!r} on the UI thread, where no modal can "
        f"answer; a /plugin command that asks belongs in "
        f"plugin_commands._WORKER, which runs in a worker")


def _cmd_plugin(app: VenastineApp, args: str) -> None:
    """ROADMAP_v4 §166: install and manage plugins. `core.plugin_commands`
    owns the logic and every word, which the CLI prints too; this lends it
    the transcript, ConfirmScreen and SecretScreen. `list`, `info` and
    `install` can reach GitHub and `key` waits for one to be typed, so they
    run in a worker, and the trust modal is asked from there with
    `ask_confirm_blocking` -- whose timeout and shutdown release both answer
    no, so nothing is written without a yes."""
    from core import plugin_commands

    if not plugin_commands.needs_worker(args):
        plugin_commands.run(args, plugin_commands.Shell(
            out=app._transcript.write_system,
            error=app._transcript.write_error,
            confirm=_plugin_confirm_on_the_ui_thread,
            ask_secret=_plugin_confirm_on_the_ui_thread))
        return

    def confirm(title: str, body: str) -> bool:
        label = "Replace" if title.startswith("Replace") else "Install"
        return app.ask_confirm_blocking(title, body, label)

    def work() -> None:
        shell = plugin_commands.Shell(
            out=lambda line: app.call_from_thread(
                app._transcript.write_system, line),
            error=lambda line: app.call_from_thread(
                app._transcript.write_error, line),
            confirm=confirm,
            ask_secret=lambda title, body: app.ask_secret_blocking(
                title, body, "Continue"))
        try:
            plugin_commands.run(args, shell)
        except Exception:  # noqa: BLE001 - reported, the session survives
            logger.exception("/plugin failed")
            app.call_from_thread(
                app._transcript.write_error,
                "/plugin failed. The error is in logs/app.log; the session "
                "is intact, and nothing half-installed was kept.")

    app.run_worker(work, thread=True, exit_on_error=False, name="plugin")


def _plugin_rows(argument: str) -> list:
    """The panel's offers after `/plugin ` (ROADMAP_v4 §166, PN19): the
    subcommands, then installed plugins, then a plugin's own settings and
    their values -- `/config`'s picker over what a plugin declares."""
    from core import plugin_commands

    return [SlashCommand(line, note, _cmd_plugin)
            for line, note in plugin_commands.completions(argument)]


def _cmd_doctor(app: VenastineApp, args: str) -> None:
    """ROADMAP_v3 §109 (LC1, LC3, LC5, LC7): read-only launch, posture,
    provider flags, tool permissions and sandbox report.

    Runs in a background worker thread so local Docker/Podman or WSL probes
    never freeze the UI thread, and writes directly into the transcript so
    the output stays selectable and copyable with `/copy`.
    """
    if args.strip():
        app._transcript.write_error("Usage: /doctor (takes no arguments).")
        return
    from core import doctor, workspace_trust

    settings = app._settings or config_loader.get_settings()
    tui_effort = (settings.get("tui") or {}).get("effort")
    project_path = config_loader.get_project_path()
    has_content = (
        bool(workspace_trust.content_files(project_path))
        if project_path else False
    )
    trusted = workspace_trust.is_trusted(project_path) if project_path else None
    provider_origin = (
        app._provider_origin
        or doctor.describe_provider_origin(
            None,
            settings,
            remembered=bool(app._model_restored),
        )
    )
    model_origin = (
        app._model_origin
        or doctor.describe_model_origin(
            None,
            settings,
            remembered=bool(app._model_restored),
        )
    )
    effort_origin = (
        app._effort_origin
        or doctor.describe_effort_origin(
            "--effort" if app._effort_pinned else None,
            settings,
            tui_effort=tui_effort,
        )
    )
    ctx = doctor.DoctorContext(
        surface="tui",
        mode="chat",
        provider=app.provider_name,
        provider_origin=provider_origin,
        model=app.model,
        model_origin=model_origin,
        effort=app.effort,
        effort_origin=effort_origin,
        project_path=project_path,
        project_trusted=trusted,
        has_project_content=has_content,
        active_agent=(app.active_agent.name
                      if app.active_agent is not None else None),
        active_skills=tuple(app.active_skills),
        mcp_connected=True,
    )

    def show(lines: list) -> None:
        for line in lines:
            app._transcript.write_system(line)

    def work() -> None:
        try:
            lines = doctor.report_lines(ctx)
        except Exception as exc:  # noqa: BLE001 -- reported to the user
            lines = [f"/doctor failed: {exc}"]
        app.call_from_thread(show, lines)

    app.run_worker(work, thread=True, exit_on_error=False, name="doctor")


def _cmd_network(app: VenastineApp, args: str) -> None:
    """ROADMAP_v3 §53 (IO13): every network meter, its use and its room.

    The lines are `_net_common.network_report`'s, which the CLI prints
    too. Read-only: a ceiling is set in config.yaml, like every other
    limit, so there is no argument to take.
    """
    from tools.builtin import _net_common

    for line in _net_common.network_report():
        app._transcript.write_system(line)
    app.refresh_network_line(force=True)


def _cmd_usage(app: VenastineApp, args: str) -> None:
    """ROADMAP_v3 §97 (UF4, UF6, UF7): what this thread caused to be
    billed since it was opened, by source and then by model.

    The lines are `core.usage_view.report_lines`'s, which the CLI prints
    too, over the app's ledger. Its "this thread" section is the span
    the usage line's `billed` covers. Reads no memory, so asking writes
    no thread row.

    ROADMAP_v3 §108 (PW5): `--run <id>` is one stored research run's
    totals, each pass and then the run, and a bare `--run` opens a picker
    of stored runs first, as `/research --resume` does. The record is read
    on the UI thread, in a command handler, so a failure is written rather
    than raised -- `_pick_run_to_resume`'s rule, for its reason.
    """
    try:
        wanted = usage_view.parse_args(args)
    except ValueError as e:
        app._transcript.write_error(f"{e}.")
        return
    if wanted is None:
        for line in usage_view.report_lines(app._usage):
            app._transcript.write_system(line)
        return
    if wanted is usage_view.RUN_PICKER:
        _pick_run_for_usage(app)
        return
    from core.reasoning.resume import RunNotFound, find_stored_run
    try:
        run_id = find_stored_run(wanted)
    except RunNotFound as e:
        app._transcript.write_error(f"/usage --run: {e}.")
        return
    except Exception as e:  # noqa: BLE001 -- see the docstring
        app._transcript.write_error(f"Could not list research runs: {e}")
        return
    _write_run_usage(app, run_id)


def _write_run_usage(app: VenastineApp, run_id) -> None:
    """One stored run's totals into the transcript (§108 PW5)."""
    from core.reasoning.pipeline_storage import load_pipeline_run
    try:
        record = load_pipeline_run(run_id)
    except Exception as e:  # noqa: BLE001 -- see _cmd_usage's docstring
        app._transcript.write_error(f"Could not read research run: {e}")
        return
    for line in usage_view.run_report_lines(record):
        app._transcript.write_system(line)


def _pick_run_for_usage(app: VenastineApp) -> None:
    """The picker behind a bare `/usage --run` (ROADMAP_v3 §108, PW5):
    every stored run, newest first, finished or not."""
    from core.reasoning.pipeline_storage import list_pipeline_runs
    try:
        runs = list_pipeline_runs()
    except Exception as e:  # noqa: BLE001 -- see _cmd_usage's docstring
        app._transcript.write_error(f"Could not list research runs: {e}")
        return

    def chosen(run_id) -> None:
        if run_id is not None:
            _write_run_usage(app, run_id)

    app.push_screen(UsageRunPickerScreen(runs), chosen)


def _cmd_trigger(app: VenastineApp, args: str) -> None:
    """Override the working-set compaction ceiling for this session.

    THE NUMBER THAT DECIDES WHEN THIS CHAT COMPACTS, as an ABSOLUTE size.
    Since batch 44 the DEFAULT it overrides is a fraction of the model's
    context window rather than a flat 40k, so setting an absolute here is
    now the exception rather than the shape of the thing. It is measured
    against the whole prompt the provider was sent -- system prompt, tool
    schemas, catalogs, memories, then the conversation -- not against the
    conversation alone.

    EPHEMERAL, unlike /window, and that is the difference between them: a
    window is a fact about a deployment and is remembered, while this is a
    knob for a thread that is behaving badly. Bound to this
    (provider, model), cleared by /model, never written to disk.
    """
    from core import session

    if not args:
        _report_override(app, session.TRIGGER)
        return
    if args.strip().lower() in ("off", "clear", "auto"):
        dropped = session.clear(session.TRIGGER)
        app._transcript.write_system(
            "Compaction-trigger override cleared." if dropped
            else "No compaction-trigger override was set.")
        return

    tokens, error = _parse_token_count(args)
    if error:
        app._transcript.write_error(f"/trigger {error}")
        return

    # Validated EAGERLY, against the same function the automatic path
    # uses, exactly as /compact does. Without this a too-small value is
    # accepted here and raises ValueError later inside should_compact() --
    # on the hot path, mid-turn, a long way from the command that caused
    # it. The message names which dependent floor blocks it.
    try:
        config_loader.effective_compaction({"trigger_tokens": tokens})
    except ValueError as e:
        app._transcript.write_error(f"/trigger {tokens:,} rejected: {e}")
        return

    session.set_trigger(app.provider_name, app.model, tokens)
    app._transcript.write_system(
        f"Compaction trigger {_k(tokens)} for {app.provider_name} | "
        f"{app.model}, this session only.")

    # Say it out loud when the thread is ALREADY over the new number. The
    # fold is legitimate and costs one compaction -- compact() returns
    # "no-progress" on every evaluation after it, so there is no runaway --
    # but arriving unannounced would read as the command having done
    # something it did not.
    # app._memory, NOT app.memory: the property CREATES a thread on first
    # use and persists a ConversationThread row. Setting a trigger before
    # the first message is a supported thing to do -- it is half of what
    # this command is for -- and doing it through the property would leave
    # the phantom empty thread that property's own docstring exists to
    # describe having fixed.
    used = app._memory.last_input_tokens if app._memory is not None else 0
    if used and used >= tokens:
        app._transcript.write_system(
            f"This thread is at {_k(used)}, so expect one compaction on the "
            f"next step.")

    app._transcript.write_system(
        "Cleared by /model, or by /trigger off. Never saved.")


def _reported_window(app: VenastineApp):
    """What the provider said for the mounted model, or None.

    Cache-only (batch 30's known_context_window), so this never makes a
    call from a command handler on the UI thread.
    """
    try:
        from core.client import known_context_window

        return known_context_window(app.provider_name, app.model)
    except Exception:  # noqa: BLE001 -- a report must not fail the command
        return None


def _report_override(app: VenastineApp, key: str) -> None:
    """The bare `/window` and `/trigger` form: the value AND where it came
    from.

    Provenance is the point. Four sources can answer for the window and
    three for the trigger, and a number with no source attached is what
    makes someone edit the wrong one.
    """
    from core import session

    if key == "window":
        from core import model_windows

        effective = compaction.context_limit(app.model, app.provider_name)
        if model_windows.window_for(app.provider_name, app.model):
            source = f"remembered for {app.provider_name} | {app.model}"
        elif _reported_window(app) is not None:
            source = f"reported by {app.provider_name}"
        elif compaction._normalized(app.model) in config.MODEL_CONTEXT_WINDOWS:
            source = config_schema.fact_origin(
                compaction._normalized(app.model), "context_window")
        else:
            source = ("default_context_window in config.yaml "
                      "(no entry for this model)")
        app._transcript.write_system(
            f"Context window: {effective:,} — {source}.")
        app._transcript.write_system(
            "Usage: /window <tokens|off>. Moves the chat compaction "
            "trigger, the research-pass backstop and the summarizer's "
            "input budget.")
        return

    entry = session.state().get(key)

    _, compact_at = compaction.thresholds(
        app.model, provider_name=app.provider_name)
    source = (f"session override for {entry[0]} | {entry[1]}" if entry
              else "config/settings default")
    app._transcript.write_system(
        f"Compaction trigger: {compact_at:,} — {source}.")
    app._transcript.write_system(
        "Usage: /trigger <tokens|off>. An absolute prompt size, not a "
        "margin below the window.")


def _cmd_compact(app: VenastineApp, args: str) -> None:
    """Compact the current thread now, rather than waiting for the
    trigger. §21: a user-facing summary is the same machinery invoked
    deliberately instead of by a token threshold.

    Runs on a worker because it is a model call. Nothing here bypasses the
    floors -- a manual compaction protects the recent turns exactly as an
    automatic one does, since "summarize this conversation" and "throw
    away what I just said" are different requests.
    """
    if app.refuse_if_occupied("compact this thread"):
        return
    if app._memory is None:
        app._transcript.write_error("Nothing to compact — this thread is empty.")
        return

    overrides, error = compaction.parse_compact_args(args)
    if error:
        app._transcript.write_error(error)
        return
    try:
        # Validate BEFORE spending a model call, and against the same
        # function the automatic path uses, so `/compact --strength 9`
        # reports the range rather than failing inside a worker.
        config_loader.effective_compaction(overrides)
    except ValueError as e:
        app._transcript.write_error(str(e))
        return

    memory = app.memory
    app._busy = True
    app._transcript.write_system("Compacting this conversation…")

    def _work() -> None:
        try:
            outcome = compaction.compact(
                memory, app.model, app.provider_name, overrides=overrides,
                # Batch 59. A manual /compact runs the compactor agent in
                # its own worker with nothing above it, so its span is the
                # root of the stack rather than one level down.
                activity=getattr(app, "_activity", None), depth=0)
        except Exception as e:  # noqa: BLE001 — same containment as the loop's
            app.call_from_thread(
                app._transcript.write_error, f"Compaction failed: {e}")
            return
        finally:
            app.call_from_thread(setattr, app, "_busy", False)
        # Batch 16 (#44): compact() reports EVERY outcome as data now --
        # folded, blocked, all-pinned, missing-agent, no-progress,
        # reentrant, failed (#136: the empty-summary outcome, which also
        # carries kind=compaction_failed now) -- each carrying its own
        # line, so a manual /compact can never answer "nothing happened"
        # for five different reasons.
        app.call_from_thread(app._transcript.write_system,
                             f"— {outcome['text']} —")
        # ROADMAP_v3 §128 (CX2). The fold changed the figure; nothing else
        # redraws the line until the next turn's first event.
        app.call_from_thread(app.refresh_usage_line)

    app.run_worker(_work, thread=True, exit_on_error=False, name="compact")


def _cmd_claims(app: VenastineApp, args: str) -> None:
    """Open the claims view for this session's run, or a stored one."""
    app.show_claims(args.strip())


# Narrow to broad, which is the order /help prints them in. `all` stays
# last because it is the superset (#140): the transcript entire, plus the
# report and the claims that never reach it.
_COPY_TARGETS = ("last", "report", "claims", "conversation", "all")

# (#30/#32) The picker caps its list and says so; older threads stay
# reachable by id through /resume. A modal listing thousands of rows is
# its own usability defect, and with activity ordering the cap costs the
# least it can -- the threads most likely to be wanted survive it.
PICKER_THREAD_LIMIT = 200


def _cmd_copy(app: VenastineApp, args: str) -> None:
    """Copy something out of the session (§26).

    BUILT when the pinned textual (1.0.0) had no text selection, so this
    was the only way to get text out of the transcript. The pin moved to
    8.2.8, whose screen selects text (since 2.0.0, not 3.x as this used to
    say), and ROADMAP_v3 §103 made the transcript implement it: a drag and
    ctrl+c copy what is drawn. This stays for what a selection cannot do
    -- a whole answer or the whole conversation without scrolling to it,
    its SOURCE text rather than the wrapped rows, and `--file`.

    App.copy_to_clipboard writes OSC 52, and OSC 52 CANNOT BE CONFIRMED:
    the terminal either honours the escape sequence or silently ignores
    it, and nothing comes back either way. Windows Terminal supports it;
    some multiplexers strip it. So the message below says what was sent
    rather than claiming it arrived, and --file is the route that provably
    worked -- reporting a false success with no recourse is the worse
    failure, since the user only finds out when they paste.
    """
    target, path, error = _parse_copy_args(args)
    if error:
        app._transcript.write_error(error)
        return

    text, described = _copy_payload(app, target)
    if text is None:
        app._transcript.write_error(f"Nothing to copy: {described}.")
        return

    if path is not None and (app.is_web or hosted.is_shared()):
        # ROADMAP_v3 §79. In a browser tab the reader's disk is the one
        # that matters, and a path here would name the SERVER's -- in a
        # shared deployment, a server every visitor shares. Textual hands
        # the text to the browser as a download instead, under the file's
        # NAME only, so no directory the visitor typed is ever touched.
        import io

        name = Path(path).name or "venastine.txt"
        app.deliver_text(io.StringIO(text), save_filename=name)
        app._transcript.write_system(
            f"Sent {described} ({len(text)} chars) as a download: {name}.")
        return

    if path is not None:
        try:
            written = Path(path).expanduser()
            written.write_text(text, encoding="utf-8")
        except OSError as e:
            app._transcript.write_error(f"Could not write {path}: {e}")
            return
        app._transcript.write_system(
            f"Wrote {described} ({len(text)} chars) to {written}.")
        return

    app.copy_to_clipboard(text)
    app._transcript.write_system(
        f"Sent {described} ({len(text)} chars) to the clipboard. If nothing "
        f"pastes, this terminal is dropping OSC 52 — use "
        f"/copy {target} --file <path>.")


_COPY_USAGE = (f"Usage: /copy [{'|'.join(_COPY_TARGETS)}] [--file <path>]")


def _parse_copy_args(args: str):
    """(target, path, error). `path` is None when --file was not given.

    Same shape as core.compaction.parse_compact_args, including that an
    unrecognised option is an ERROR rather than something to ignore --
    silently dropping `--fiel out.txt` would send the text to a clipboard
    the user has just said they cannot use, and report success.
    """
    tokens = args.split()
    target = "last"
    index = 0
    if tokens and not tokens[0].startswith("--"):
        target = tokens[0].lower()
        index = 1
    path = None
    while index < len(tokens):
        token = tokens[index]
        if token == "--file":
            index += 1
            if index >= len(tokens):
                return None, None, f"--file needs a path. {_COPY_USAGE}"
            path = tokens[index]
        elif token.startswith("--file="):
            path = token.split("=", 1)[1]
            if not path:
                return None, None, f"--file needs a path. {_COPY_USAGE}"
        else:
            return None, None, f"Unknown option {token!r}. {_COPY_USAGE}"
        index += 1
    if target not in _COPY_TARGETS:
        return None, None, f"Unknown copy target {target!r}. {_COPY_USAGE}"
    return target, path, None


def _copy_payload(app: VenastineApp, target: str):
    """(text, description), with text None when there is nothing."""
    if target == "last":
        # From the transcript's entry log, not from a field beside it --
        # see Transcript.last_answer for what the field got wrong.
        return (app._transcript.last_answer() or None), "the last response"
    if target == "report":
        # §110 (AD2): what the run showed as its report, so the annotated
        # draft under report_style: draft-first.
        from core.reasoning.annotated_draft import shown_report
        run = app._last_run
        return ((shown_report(run) or None) if run and run.final_report
                else None), "the research report"
    if target == "conversation":
        # Batch 48. `/copy all` is everything on screen, harness lines
        # included, and that is what its name promises and what #140
        # settled. But the thing most often wanted is the exchange
        # without /help's output, without `Resumed thread <uuid>.`,
        # without `— end of N replayed entries —` and without the
        # banner -- so that is a target of its own rather than a
        # narrowing of the one whose name says everything.
        return (app._transcript.as_text(CONVERSATION_ROLES).strip() or None,
                "this conversation")
    if target == "claims":
        run = app._last_run
        claims = ([vars(c) for c in run.claims] if run and run.claims
                  else list(app._live_claims.values()))
        if not claims:
            return None, "the claim list"
        return json.dumps(claims, indent=2, default=str), "the claim list"
    # all
    # #140: "all" is a SUPERSET, not just the transcript. The transcript
    # never carries the claims (on_research_finished advertises them as
    # one line pointing at /claims), and it carries the report only as
    # rendered answer text -- so before this change the one target whose
    # name promised everything carried the least. Sections are omitted
    # when there is nothing in them; with no run at all this is exactly
    # the payload it always produced.
    parts = [app._transcript.as_text() or ""]
    report, _ = _copy_payload(app, "report")
    if report:
        parts.append("\n\n## Report\n\n" + report)
    claims, _ = _copy_payload(app, "claims")
    if claims:
        parts.append("\n\n## Claims\n\n" + claims)
    return ("".join(parts).strip() or None), "this session"


def _cmd_thinking(app: VenastineApp, args: str) -> None:
    """Show or hide reasoning inline for this session (§38).

    Persists nothing, matching /effort and /model -- `tui.show_thinking`
    in settings.json is the durable answer, and batch 36's rule is that
    nothing writes to that file. Unlike /effort this is safe mid-turn, so
    there is no _busy refusal: it takes effect on the next span, and the
    current one is closed cleanly in whichever form it was being shown.
    """
    word = args.strip().lower()
    if not word:
        state = "shown" if app._show_thinking else "hidden"
        app._transcript.write_system(
            f"[thinking is {state} — /thinking on|off]")
        return
    if word in ("on", "show", "true"):
        wanted = True
    elif word in ("off", "hide", "false"):
        wanted = False
    else:
        app._transcript.write_error(
            f"[unknown option {word!r} — /thinking [on|off]]")
        return
    if wanted == app._show_thinking:
        app._transcript.write_system(
            f"[thinking already {'shown' if wanted else 'hidden'}]")
        return
    # Close the live span BEFORE the flag moves, so it ends in the form it
    # was drawn in rather than half in each.
    app._end_thinking()
    app._show_thinking = wanted
    app._transcript.write_system(
        f"[thinking {'shown' if wanted else 'hidden'} for this session; "
        f"set tui.show_thinking in settings.json to keep it]")


def _cmd_quit(app: VenastineApp, args: str) -> None:
    app.quit_with_sessions()


# ---------------------------------------------------------------------------
# ---- §45 (SQ7): the two pipeline model roles that are not the session model
# ---------------------------------------------------------------------------
#
# `/critic` and `/embedder` are `_cmd_model` with one difference each, so
# the parsing, the provider check and the busy refusal are shared rather
# than written twice. What differs is what a role MEANS when it is unset:
# an absent critic silently routes every pass to the generator, which is
# the thing §11 exists to prevent; an absent embedder falls back to the
# grounding model's own similarity, which §45 designed for and warns about
# once per run.


def _pipeline_role_args(app: VenastineApp, args: str, command: str):
    """(provider, model) for a `/critic`-shaped command, or None.

    None means the handler has already written the reason. Shared with
    `_cmd_model`'s rules verbatim -- an unknown provider REFUSES, because
    api_initialization would raise the same ValueError on the next run, a
    long way from the typo that caused it.
    """
    import credentials

    parts = args.split()
    if len(parts) == 1:
        provider, model = app.provider_name, parts[0]
    elif len(parts) == 2:
        provider, model = parts[0].upper(), parts[1]
    else:
        app._transcript.write_error(
            f"Usage: /{command} <name>, or /{command} <PROVIDER> <name>, "
            f"or /{command} off.")
        return None

    providers = credentials.load_provider_data()
    if provider not in providers:
        app._transcript.write_error(
            f"Unknown provider {provider!r}. Configured: "
            f"{', '.join(sorted(providers)) or 'none'}.")
        return None
    # WARN, don't refuse -- _cmd_model's rule, through its one test. An
    # OpenAI-compatible endpoint running locally legitimately takes no key,
    # and the ChatGPT plan has none at all (§83, batch 189).
    import credentials

    missing = credentials.missing_credential_message(
        provider, providers[provider])
    if missing:
        app._transcript.write_error(missing)
    return provider, model


def _clear_pipeline_role(app: VenastineApp, role: str, label: str) -> None:
    """`/critic off`. Three outcomes, because the store has three.

    "Cleared" is not the same as "unset": config.yaml may still answer, and
    saying otherwise would be a lie about behaviour the next run will
    show. So the sentence names what is in force AFTERWARDS.
    """
    from core import pipeline_models

    outcome = pipeline_models.forget(role)
    if outcome == "failed":
        # The WARNING inside forget() has already reached the transcript
        # through TranscriptLogHandler.
        app._transcript.write_error(f"The remembered {label} could not be cleared.")
        return
    if outcome == "absent":
        app._transcript.write_system(f"No {label} was remembered.")
    else:
        app._transcript.write_system(f"Remembered {label} cleared.")
    remaining = pipeline_models.resolve(role)
    if remaining:
        app._transcript.write_system(
            f"config.yaml still sets {label}: {remaining['provider_name']} | "
            f"{remaining['model']}.")


def _cmd_critic(app: VenastineApp, args: str) -> None:
    """Route the grounding and critic passes to a different model.

    §11's routing, finally reachable without editing the checkout (§45,
    SQ7). It has always been `config.CRITIC_MODEL` and nothing else, which
    made this project's own stated methodology -- "a model checking its
    own output for errors shares that model's blind spots" -- available
    only to whoever could edit installed source.

    Applies to Pass 3a, Pass 3b and Pass 6b. It takes effect on the NEXT
    run: the pipeline resolves the pair when it starts, so a run already
    in flight keeps the critic it began with. That is also why this
    refuses while busy.

    NOT cleared by /model, unlike §21's per-model session overrides. The
    whole point of a critic is that it is a DIFFERENT model from the
    generator; clearing it when the generator changes would silently
    restore the arrangement it exists to avoid.
    """
    from core import pipeline_models

    if not args:
        current = pipeline_models.resolve("critic")
        if current:
            source = ("remembered" if pipeline_models.remembered("critic")
                      else "config.yaml")
            app._transcript.write_system(
                f"Critic model: {current['provider_name']} | "
                f"{current['model']} ({source}).")
        else:
            app._transcript.write_system(
                f"No critic model set — passes 3a, 3b and 6b run on "
                f"{app.provider_name} | {app.model}, the same model that "
                f"generated the claims.")
        app._transcript.write_system(
            "Usage: /critic <name>, or /critic <PROVIDER> <name>, or "
            "/critic off.")
        return

    if app.refuse_if_occupied("change the critic model"):
        return

    if args.strip().lower() in ("off", "clear", "auto", "none"):
        _clear_pipeline_role(app, "critic", "critic model")
        return

    resolved = _pipeline_role_args(app, args, "critic")
    if resolved is None:
        return
    provider, model = resolved

    app._transcript.write_system(
        f"Critic model set to {provider} | {model}. Passes 3a, 3b and 6b "
        f"will use it from the next research run.")
    if provider == app.provider_name and model == app.model:
        # Said, not refused. A single-model setup is a legitimate thing to
        # want; silently accepting it while §11's rationale says the
        # opposite is what would be wrong.
        app._transcript.write_error(
            "That is the same model that generates the claims, so the "
            "critic passes will share its blind spots — which is the "
            "arrangement critic routing exists to avoid.")
    if pipeline_models.remember("critic", provider, model):
        app._transcript.write_system("Remembered for the next launch.")


def _cmd_embedder(app: VenastineApp, args: str) -> None:
    """Choose the model that scores how close a source is to a claim.

    §45 (SQ2). Without one, `similarity_score` is the grounding model's
    own estimate of how well a source it chose supports a claim it is
    checking, under an anchored rubric. With one, it is a cosine between
    the claim and the passage the source actually contains.

    THE SELECTION IS PROBED, not looked up in a table. A one-token
    embedding validates the provider, the model slug and the key in a
    single measurement and reports the dimension; a static
    `supports_embeddings` list would be a guess that goes stale as
    providers add endpoints, and the failure it guesses wrong about
    arrives three passes into a research run. The probe runs in a worker
    for `start_effort_lookup`'s reason -- an HTTP call on the UI thread
    freezes the whole app until it returns.
    """
    from core import pipeline_models

    if not args:
        current = pipeline_models.resolve("embedder")
        if current:
            source = ("remembered" if pipeline_models.remembered("embedder")
                      else "config.yaml")
            app._transcript.write_system(
                f"Embedder: {current['provider_name']} | {current['model']} "
                f"({source}).")
        else:
            app._transcript.write_system(
                "No embedder set — source similarity is scored by the "
                "grounding model itself, which is a self-report. Set one "
                "for an objective cosine.")
        app._transcript.write_system(
            "Usage: /embedder <name>, or /embedder <PROVIDER> <name>, or "
            "/embedder off.")
        return

    if app.refuse_if_occupied("change the embedder"):
        return

    if args.strip().lower() in ("off", "clear", "auto", "none"):
        _clear_pipeline_role(app, "embedder", "embedder")
        return

    resolved = _pipeline_role_args(app, args, "embedder")
    if resolved is None:
        return
    provider, model = resolved

    app._transcript.write_system(f"Checking {provider} | {model}…")
    app.start_embedder_probe(provider, model)


def _cmd_submodel(app: VenastineApp, args: str) -> None:
    """Choose the model spawned subagents run on (ROADMAP_v3 §57).

    What it says and stores is `core.connect.submodel_command`'s, which the
    CLI's handler prints too (SM11); this adds only the TUI's two parts.
    The BUSY REFUSAL, for /critic's reason in a sharper form: a spawn
    reads the pair when it starts, so a change made mid-turn would put the
    rest of that turn's children on a model the turn did not begin with.
    And the HEADER, which names the pair while one is set (SM10).
    """
    if args.strip() and app.refuse_if_occupied("change the submodel"):
        return
    for kind, text in model_connect.submodel_command(args, app.provider_name):
        if kind == "error":
            app._transcript.write_error(text)
        else:
            app._transcript.write_system(text)
    app.refresh_status()


def _cmd_fallback(app: VenastineApp, args: str) -> None:
    """Choose the second model (ROADMAP_v4 §180, FB2): what a turn or a
    research pass goes on with when its provider stops a reply for its
    content. `core.connect.fallback_command` decides and says it, for both
    shells; refused while something runs, for /critic's reason."""
    if args.strip() and app.refuse_if_occupied("change the second model"):
        return
    for kind, text in model_connect.fallback_command(
            args, app.provider_name, app.model):
        if kind == "error":
            app._transcript.write_error(text)
        else:
            app._transcript.write_system(text)


# ---------------------------------------------------------------------------
# ---- /config (batch 84) ---------------------------------------------------
# ---------------------------------------------------------------------------
#
# THE ROWS ARE `SlashCommand`s WHOSE NAME IS THE WHOLE LINE, and that is the
# whole trick. `SlashSuggest._entry` draws `"/" + command.name` and
# `PromptInput._complete` writes `"/" + command.name + " "`, so a row named
# `config max_tokens` renders as `/config max_tokens ● …` and completes to
# exactly the text that dispatches. The panel, its row budget, its sliding
# window and the four keys it spends are untouched by this feature -- the only
# change anywhere near them is `CommandRegistry.matching` learning to ask the
# command what comes after its own name.
#
# The trailing space `_complete` appends is not incidental either: it is what
# asks this function for the next stage. Typing a key and pressing tab moves
# from the key list to that key's value list in one keystroke.


def _config_value_choices(row, typed: str) -> list:
    """The values to offer for `row`, given what has been typed so far.

    A CLOSED VOCABULARY IS OFFERED WHENEVER IT MATCHES; A FREE-FORM VALUE IS
    OFFERED ONLY INTO AN EMPTY SLOT. That asymmetry is a bug fix rather than
    a preference. `enter` completes while the panel is open, so a number
    offered against a half-typed number would be taken INSTEAD of what was
    being typed: with the shipped 16000 on offer, typing `/config max_tokens
    1` and pressing enter to send would silently write 16000, because `16000`
    starts with `1`. A bool or a Literal cannot do that -- completing one is
    the only reason to have typed its first letter.
    """
    if "|" in row.values:
        return [choice.strip() for choice in row.values.split("|")
                if choice.strip().startswith(typed)]
    if row.kind in ("words", "ordered"):
        verb, space, word = typed.partition(" ")
        if verb == "remove" and space:
            return [f"remove {item}" for item in row.in_file or ()
                    if isinstance(item, str) and item.startswith(word)]
        return [choice for choice in ("add", "remove")
                if choice.startswith(typed)] if not space else []
    if typed:
        return []
    if row.kind == "pair":
        # `off` is the only single token this kind takes; a pair is two.
        return ["off"]
    return [config_edit.shown(row.in_file)]


def _remembered_for_panel() -> "tuple[str, str] | None":
    """The `/model` store's whole pair, or None.

    A STORE FACT for the panel, deliberately unvalidated: staleness and
    provider checks belong to `_startup_model`, which alone knows the flags
    that outrank them. `KeyRow` labels it remembered rather than running,
    so the row stays true however the session resolved; `_cmd_config`
    (which has the app) turns it into the authoritative sentence.
    """
    record = preferences.load_model()
    if record is None:
        return None
    return record["provider"], record["model"]


#: `_config_read`'s answer when the file could not be read. A sentinel
#: rather than None, because None is a real answer from `find()`.
_UNREADABLE = object()


def _config_read(app: VenastineApp, read):
    """`read()`, or `_UNREADABLE` after writing why the file cannot answer.

    THE PRODUCER'S SENTENCE, NOT THE GENERIC ONE. Every reader in
    `config_edit` raises `ValueError` naming `config.yaml` and the remedy
    when the document has moved under the session (batch 155), and the
    documented workflow is exactly how it moves -- `explain()` tells
    every container row to "Edit it in config.yaml" and nothing re-reads
    the file (UN1).

    WITHOUT THIS THE COMMAND STILL SURVIVED, which is why this is about
    the sentence and not about a crash. Batch 135 contains `dispatch()`
    at its call site, so a handler raising here prints "/config failed.
    The error is in logs/app.log; the session is intact." -- true, and
    not an answer to "I just edited that file".

    `OSError` travels with `ValueError` because `read_text` raises it for
    the file being gone or locked, and its message names the path too.
    """
    try:
        return read()
    except (ValueError, OSError) as exc:
        app._transcript.write_error(str(exc))
        return _UNREADABLE


def _config_rows(argument: str) -> list:
    """The panel's offers after `/config `. Keys first, then that key's
    values once a space follows it.

    CONTAINED, because the right answer to "what can I complete" over an
    unreadable file is nothing. The catalogue parses `config.yaml`, which
    raises if the file has been deleted, locked by an editor or an
    antivirus scan, or saved as UTF-16.

    NOT BECAUSE AN EXCEPTION HERE WOULD KILL THE APP -- it would have,
    and this docstring said so, and that stopped being true one batch
    later: `CommandRegistry.matching` has contained `command.complete`
    since batch 135 and logs it. This clause stays because it
    is narrower and quieter than that one: the four shapes named above
    are an unreadable FILE rather than a broken completer, and the panel
    should offer nothing without writing a traceback to app.log every
    keystroke while someone edits in another window. `/config <key>` is
    where the loader's message, which names the file and the remedy,
    belongs.
    """
    typed = argument.lstrip()
    key, space, value_text = typed.partition(" ")
    remembered = _remembered_for_panel()
    try:
        if not space:
            return [SlashCommand(f"config {row.name}", row.summary,
                                 _cmd_config)
                    for row in config_edit.matching(key, remembered)]
        row = config_edit.find(key, remembered)
    except (ValueError, OSError):
        return []
    if row is None or not row.settable:
        return []
    # The FILE's value, because that is what a write replaces. Once a value
    # has been written this session the two diverge, and offering "replaces
    # 16000" over a file that already says 18000 is the drift batch 85 is
    # about.
    in_file = config_edit.shown(row.in_file)
    rows = []
    for choice in _config_value_choices(row, value_text):
        note = ("what the file says" if choice == in_file
                else f"replaces {in_file}")
        rows.append(SlashCommand(f"config {key} {choice}", note, _cmd_config))
    return rows


def _cmd_config(app: VenastineApp, args: str) -> None:
    """Browse and set the values in `config.yaml` (debt item 20).

    On its own it opens the list of every setting (ROADMAP_v4 §177). With a
    name it explains one, with a value it writes it: through a round trip
    that keeps the file's comments, and applied by relaunching -- because
    `config.py` binds at import and `security/posture.py` depends on that
    (UN1), so there is no honest way to move a value in a running process.
    """
    # ROADMAP_v3 §79 (HD4). config.yaml is ONE file in the install tree,
    # and in a shared deployment every visitor's session reads it -- a
    # write here would change the harness under all of them, and it is
    # also how a disabled tool would be turned back on.
    if hosted.is_shared():
        app._transcript.write_error(
            "/config is off in this shared demo: config.yaml is one file "
            "that every visitor's session reads. It works in a local "
            "install and in a private single-user deployment.")
        return
    text = args.strip()
    if not text:
        _config_open(app)
        return
    if text == "--cancel-restart":
        if app._pending_restart is None:
            app._transcript.write_error("No restart is queued.")
            return
        app._pending_restart = None
        app._transcript.write_system(
            "Restart cancelled. The change is still written and will apply "
            "whenever you next launch.")
        return

    name, _, value_text = text.partition(" ")
    remembered = _remembered_for_panel()
    row = _config_read(app, lambda: config_edit.find(name, remembered))
    if row is _UNREADABLE:
        return
    if row is None:
        near = _config_read(app, lambda: config_edit.matching(name, remembered))
        if near is _UNREADABLE:
            return
        app._transcript.write_error(
            config_edit.no_such_key(name)
            + (f" Did you mean {near[0].name}?" if near else
               " Type /config to see them all."))
        return
    if not value_text.strip():
        lines = _config_read(app, lambda: config_edit.explain(
            name, remembered=remembered,
            cli_pinned=getattr(app, "_cli_pinned", False),
            session_pair=(app.provider_name, app.model)))
        if lines is _UNREADABLE:
            return
        for line in lines:
            app._transcript.write_system(line)
        return
    _config_set(app, row, value_text.strip())


def _config_say(app: VenastineApp, text: str, error: bool = False) -> None:
    """To the transcript, and under the open settings list if there is one:
    the transcript is behind it."""
    (app._transcript.write_error if error
     else app._transcript.write_system)(text)
    listing = settings_screen(app)
    if listing is not None:
        listing.notice(text)


def _config_err(app: VenastineApp, text: str) -> None:
    _config_say(app, text, error=True)


def _config_overrides(row) -> str:
    """What outranks *row* right now, or ""."""
    if (row.environment_variable
            and os.environ.get(row.environment_variable) is not None):
        return f"${row.environment_variable}"
    tier = config_loader.settings_sources().get(row.settings_key or "")
    return f"the {tier} settings.json" if tier else ""


def _config_open(app: VenastineApp) -> None:
    """Bare `/config`: the list of every setting (ROADMAP_v4 §177, CV16)."""
    shipped = config_edit.shipped_values()

    def marks(row) -> Marks:
        key = config_edit.authority_key(row.name)
        return Marks(
            changed=config_edit.differs_from(shipped, row),
            confirms=key is not None and key not in config_edit.WARNED_KEYS,
            pending=row.pending, overridden=_config_overrides(row))

    def edit(name: str, add: str = "") -> None:
        _config_edit_row(app, name, add)

    def closed(written) -> None:
        for row in _config_pending_lines():
            app._transcript.write_system(row)
        if written:
            _config_offer_restart(app, ", ".join(dict.fromkeys(written)))

    # Read once before the screen opens, so a file that cannot be read is an
    # error line and not an empty list.
    remembered = _remembered_for_panel()
    if _config_read(app, config_edit.catalogue) is _UNREADABLE:
        return
    app.push_screen(SettingsScreen(SettingsSource(
        rows=lambda: config_edit.catalogue(remembered),
        search=lambda text: config_edit.search(text, remembered),
        marks=marks, edit=edit)), closed)


def _config_pending_lines() -> list:
    """What is written and waiting for a restart, one line each."""
    try:
        pending = config_edit.pending_changes()
    except (ValueError, OSError):
        return []                       # the list already said why
    if not pending:
        return []
    return [f"{len(pending)} change(s) written and waiting for a restart:",
            *(f"  {row.name}: {config_edit.shown(row.in_session)} → "
              f"{config_edit.shown(row.in_file)}" for row in pending)]


def _config_edit_row(app: VenastineApp, name: str, add: str = "",
                     draft=None) -> None:
    """Open the editor for one setting, and write what comes back: to the
    file, or onto the setup's *draft* (ROADMAP_v4 §178, GI11)."""
    if add:
        # The shape of an entry nobody has written yet.
        name = (f"{name}.new.{add}" if name == "models"
                else f"{name}.{add}.new")
    remembered = None if draft else _remembered_for_panel()
    try:
        with draft.reading() if draft else nullcontext():
            row = config_edit.find(name, remembered)
            lines = config_edit.explain(
                name, remembered=remembered,
                cli_pinned=getattr(app, "_cli_pinned", False),
                session_pair=(app.provider_name, app.model), typed=False)
    except (ValueError, OSError) as exc:
        _config_say(app, str(exc), error=True)
        return
    if row is None:
        _config_say(app, config_edit.no_such_key(name), error=True)
        return
    if add:
        lines = [f"Takes {row.values}."]

    def check(name: str, value) -> str:
        """Why *value* cannot be written, or "". Writes nothing."""
        try:
            (draft or config_edit).propose(
                name, _config_pair(app, row, value))
        except (ValueError, OSError) as exc:
            return str(exc)
        return ""

    def done(answer) -> None:
        if answer is None:
            return
        name, value = answer
        value = _config_pair(app, row, value)
        if draft is None:
            _config_apply(app, name, value)
        else:
            _setup_choose(app, draft, name, value)

    app.push_screen(SettingEditor(row, lines, check, add), done)


# ---- ROADMAP_v4 §178: the guided installer ------------------------------------

def _setup_choose(app: VenastineApp, draft, name: str, value) -> None:
    """Take one choice onto the draft, after asking where `/config` asks
    (GI12). Nothing is written."""
    listing = settings_screen(app)

    def tell(text: str) -> None:
        if listing is not None:
            listing.notice(text)

    def take() -> None:
        draft.take(proposal)
        if listing is not None:
            listing.refresh_rows()
        tell(f"{proposal.name}: {config_edit.shown(proposal.after)}. Written "
             f"when you finish.")

    try:
        proposal = draft.propose(name, value)
    except (ValueError, OSError) as exc:
        tell(str(exc))
        return
    if not proposal.lines:
        tell(f"{name} is already {config_edit.shown(value)}.")
        return
    key = config_edit.authority_key(name)
    if key is None:
        take()
        return
    if key in config_edit.WARNED_KEYS:
        take()
        if proposal.after is True:
            tell(f"Warning: {name} decides {config_edit.AUTHORITY_EFFECT[key]}")
        return
    app.push_screen(_config_question(proposal, "Choose it"),
                    lambda confirmed: take() if confirmed
                    else tell("Nothing changed."))


def _setup_offers() -> list:
    """`[(name, label, how)]` for what `/connect` can connect here."""
    connected = model_connect.connected_providers()
    rows = []
    for preset in model_connect.PRESETS.values():
        if preset.sign_in == "chatgpt" and not _signs_in_here(preset):
            continue
        how = ("Continue with ChatGPT" if preset.sign_in == "chatgpt"
               else "Sign in" if _signs_in_here(preset) else "Paste a key")
        if preset.provider in connected:
            how += ", in place of the one here"
        rows.append((preset.name, preset.label, how))
    return rows


def _setup_custom(app: VenastineApp) -> None:
    """An endpoint of the person's own, through `/providers`' form."""
    def answered(answer) -> None:
        _provider_answered(app, None, answer)
        if answer is not None and app.setup is not None:
            name = model_connect.custom_preset(
                answer["name"], answer["url"]).provider
            import credentials

            if name in credentials.load_provider_data():
                app.setup.connected(name)

    app.push_screen(ProviderFormScreen(validate=_validate_new_provider),
                    answered)


def _setup_work(app: VenastineApp, function, done) -> None:
    """Run *function* off the UI thread and hand its answer to *done* on it."""
    def work() -> None:
        try:
            answer = function()
            app.call_from_thread(done, answer)
        except Exception:               # noqa: BLE001 -- GI5
            logger.exception("A step of the setup failed")

    app.run_worker(work, thread=True, exit_on_error=False, name="setup")


def _setup_confirm(app: VenastineApp, owner, settings: dict, done) -> None:
    """Ask once about the security settings among *settings*, each with its
    own sentence (GI12), and hand back the ones that may be taken."""
    asked = [name for name in settings if config_edit.authority_key(name)]
    if not asked:
        done(settings)
        return
    body = "\n\n".join(
        f"{name}: {config_edit.shown(settings[name])}\nThis decides "
        f"{config_edit.AUTHORITY_EFFECT[config_edit.authority_key(name)]}"
        for name in asked)

    def decided(confirmed) -> None:
        done(settings if confirmed else {
            name: value for name, value in settings.items()
            if name not in asked})

    app.push_screen(ConfirmScreen(
        "Bring these security settings too?",
        f"{body}\n\nWithout them, the rest is still brought over.",
        "Bring them"), decided)


def _setup_reset(app: VenastineApp, owner) -> None:
    """Start over with the shipped settings, after asking (GI17)."""
    import config_update

    moved = [row.name for row in config_edit.catalogue()
             if config_edit.authority_key(row.name) and row.kind != "table"
             and config_edit.differs_from(config_edit.shipped_values(), row)]
    body = ("config.yaml goes back to what this version ships with. Your file "
            "is kept beside it. Keys, chats and settings.json stay as they "
            "are.\n\n"
            + (f"These security settings go back too: {', '.join(moved)}."
               if moved else "None of your security settings changes."))

    def decided(confirmed) -> None:
        if not confirmed:
            owner.open()
            return
        try:
            kept = config_update.reset()
        except (OSError, ValueError, config_edit.ConfigChanged) as exc:
            app._transcript.write_error(
                f"config.yaml could not be put back ({exc}). Nothing changed.")
            owner.open()
            return
        owner.finished()
        app._transcript.write_system(f"Your settings from before are in {kept}.")
        app.restart_for_config("the shipped settings")

    app.push_screen(ConfirmScreen("Start over with the shipped settings?",
                                  body, "Start over"), decided)


def _setup_finish(app: VenastineApp, owner) -> str:
    """Write the draft in one go and relaunch into it (GI11), or say why not."""
    try:
        wrote = owner.draft.write()
    except config_edit.KeyMoved as exc:
        return (f"{exc.name} changed in config.yaml while this was open, so "
                f"nothing was written. Close this and open /setup again.")
    except (ValueError, OSError, config_edit.ConfigChanged) as exc:
        return f"config.yaml could not be written ({exc}). Nothing changed."
    other = False
    if owner.model_picked:
        # The field `/model` writes, so whichever of the two was used last is
        # what the next launch opens on. config.yaml has the pair as well,
        # for the line-based CLI, which reads no remembered one.
        _remember_model(app, owner.provider, owner.model)
        other = (owner.provider, owner.model) != (app.provider_name, app.model)
        # And it outranks a flag this launch was given.
        app._cli_pinned = False
    owner.finished()
    if wrote or other:
        app.restart_for_config("your setup")
    else:
        while isinstance(app.screen, ModalScreen):
            app.pop_screen()
        app._transcript.write_system("Set up. Nothing had to change.")
    return ""


def _setup_open(app: VenastineApp, why: str = "asked") -> None:
    """Open the guided installer over the app (ROADMAP_v4 §178)."""
    from tui.setup_screens import Host, Setup

    try:
        connected = model_connect.connected_providers()
        provider = (app.provider_name if app.provider_name in connected
                    else min(connected, default=""))
        model = app.model if provider == app.provider_name else ""
        owner = Setup(app, Host(
            connect=lambda name: _cmd_connect(app, name),
            keys_go=_connect_policy()[2],
            custom=lambda: _setup_custom(app), offers=_setup_offers,
            connected=lambda: sorted(model_connect.connected_providers()),
            edit=lambda owner, name, add="": _config_edit_row(
                app, name, add, owner.draft),
            work=lambda function, done: _setup_work(app, function, done),
            finish=lambda owner: _setup_finish(app, owner),
            confirm=lambda owner, settings, done: _setup_confirm(
                app, owner, settings, done),
            reset=lambda owner: _setup_reset(app, owner),
            say=app._transcript.write_system), why, provider, model)
        app.setup = owner
        owner.open()
    except Exception as exc:            # noqa: BLE001 -- GI5
        app.setup = None
        logger.exception("The setup could not open")
        if why == "asked":
            app._transcript.write_error(
                f"The setup could not open ({type(exc).__name__}). /connect, "
                f"/model and /config do the same.")


def _cmd_setup(app: VenastineApp, args: str) -> None:
    """Open the guided installer: Quick setup, or Full setup."""
    if hosted.is_shared():
        app._transcript.write_error(
            "/setup is off in this shared demo, because config.yaml is one "
            "file that every visitor's session reads. /connect connects a "
            "model for this session.")
        return
    if args.strip():
        app._transcript.write_error("Usage: /setup")
        return
    if app.refuse_if_occupied("open the setup"):
        return
    _setup_open(app)


def _config_pair(app: VenastineApp, row, value):
    """A typed "PROVIDER model" as the pair the file holds."""
    if row.kind != "pair" or not isinstance(value, str):
        return value
    if value.lower() in config_edit.NULL_WORDS:
        return None
    import credentials

    parts = value.split()
    if len(parts) not in (1, 2):
        raise ValueError(f"{row.name} takes {row.values}.")
    provider = parts[0].upper() if len(parts) == 2 else app.provider_name
    known = credentials.load_provider_data()
    if provider not in known:
        raise ValueError(f"Unknown provider {provider!r}. Configured: "
                         f"{', '.join(sorted(known)) or 'none'}.")
    return {"provider_name": provider, "model": parts[-1]}


def _config_set(app: VenastineApp, row, value_text: str) -> None:
    """Parse, validate against the whole document, then gate and write."""
    if row.kind == "pair":
        role = config_edit.PAIR_COMMANDS[row.name]
        if value_text.lower() in config_edit.NULL_WORDS:
            value = None
        else:
            resolved = _pipeline_role_args(app, value_text, role)
            if resolved is None:
                return
            value = {"provider_name": resolved[0], "model": resolved[1]}
    else:
        try:
            value = config_edit.parse_value(row, value_text)
        except ValueError as exc:
            app._transcript.write_error(str(exc))
            return

    _config_apply(app, row.name, value)


def _config_apply(app: VenastineApp, name: str, value) -> None:
    """Validate *value* against the whole document, then gate and write. The
    one route to `config.yaml`: typed, or from the settings list."""
    try:
        proposal = config_edit.propose(name, value)
    except ValueError as exc:
        # The loader's own message, naming the key and the problem. It
        # covers the cross-field invariants too: a tier threshold above the
        # one over it fails here, before anything is written.
        _config_say(app, str(exc), error=True)
        return
    except OSError as exc:
        # Validating writes a candidate beside config.yaml, and a global npm
        # prefix owned by root is not writable -- an ordinary install, not a
        # broken one. This used to escape into Textual's message handler and
        # take the app down on the first /config write of such a session.
        _config_say(
            app, f"{name} could not be validated: {exc}. Nothing changed.",
            error=True)
        return

    if not proposal.lines:
        _config_say(
            app,
            f"{name} is already {config_edit.shown(value)}. Nothing "
            f"written.")
        return

    key = config_edit.authority_key(name)
    if key is None:
        _config_write(app, proposal)
        return
    if key in config_edit.WARNED_KEYS:
        # The owner's choice for these: said, not asked. Before the write, so
        # the warning is there whether or not the write succeeds.
        if proposal.after is True:
            _config_err(
                app,
                f"Warning: {name} decides "
                f"{config_edit.AUTHORITY_EFFECT[key]}")
        _config_write(app, proposal)
        return

    def _decided(confirmed) -> None:
        if confirmed:
            _config_write(app, proposal)
        else:
            _config_say(app, "Nothing written.")

    app.push_screen(_config_question(proposal, "Write it"), _decided)


def _config_question(proposal, yes: str) -> ConfirmScreen:
    """The confirmation for one setting that decides what the harness may do."""
    name, key = proposal.name, config_edit.authority_key(proposal.name)
    # AUTHORITY. The gate is the compensating control for letting a slash
    # command reach these at all (batch 84): what makes it defensible is
    # that the person is told what the key permits, so the body is the
    # sentence for THIS key rather than a generic "are you sure".
    # `.capitalize()` LOWERCASES THE REST, and these sentences carry
    # `Docker`, `WITHOUT` and `D14` -- a product name, an emphasis and a
    # decision id, in a modal whose whole job is to say precisely what a
    # key permits. Only the first character is meant to move.
    effect = config_edit.AUTHORITY_EFFECT[key]
    # ROADMAP_v3 §141 (CP3). A preset writes every key it covers with its
    # own line, so the confirmation lists each one that moves: the person
    # is told what they are turning on, key by key, as for any other.
    also = "".join(
        f"{name}: {config_edit.shown(before)} -> {config_edit.shown(after)}\n"
        for name, before, after in proposal.also)
    body = (f"{effect[:1].upper() + effect[1:]}\n\n"
            f"{name}\n"
            f"  now:  {config_edit.shown(proposal.before)}\n"
            f"  after: {config_edit.shown(proposal.after)}\n\n"
            + (f"{also}\n" if also else "")
            + "No settings file, environment variable or tool call can "
              "change this. Writing it needs you.")
    return ConfirmScreen(f"Change {name}?", body, yes)


def _config_write(app: VenastineApp, proposal) -> None:
    """Write the validated document, then offer the relaunch.

    ONTO THE FILE AS IT IS NOW (ROADMAP_v3 §119, UC1). An authority key's
    confirmation stays open for as long as a person takes to read it, and a
    hand edit saved meanwhile used to be replaced by the document read when
    it opened. `config_edit.commit` builds the change again on the file as
    it is and keeps the other edit, or writes nothing if this key moved.
    """
    try:
        written = config_edit.commit(proposal)
    except config_edit.KeyMoved as exc:
        _config_err(
            app,
            f"{proposal.name} changed in config.yaml while this was waiting: "
            f"it is now {config_edit.shown(exc.now)}, not "
            f"{config_edit.shown(proposal.before)}. Nothing written; run "
            f"/config {proposal.name} again to change it from there.")
        return
    except config_edit.ConfigChanged:
        _config_err(
            app,
            "config.yaml changed as this change was being written. Nothing "
            "written; run the /config command again.")
        return
    except ValueError as exc:
        # Only the rebuilt change raises this here: the first was validated
        # before the confirmation opened.
        _config_err(
            app,
            f"config.yaml changed while this was waiting, and {proposal.name} "
            f"cannot be written onto it as it is now: {exc} Nothing written.")
        return
    except OSError as exc:
        _config_err(
            app,
            f"config.yaml could not be written ({exc}). Nothing changed. "
            f"An installed copy may sit in a directory you cannot write.")
        return
    if written is not proposal:
        _config_say(
            app,
            "config.yaml had changed since this was asked for. The change "
            "was made on top of it, and the other edit is kept.")
    _config_say(
        app,
        f"config.yaml: {written.name} is now "
        f"{config_edit.shown(written.after)} "
        f"(was {config_edit.shown(written.before)})"
        + (f", and {len(written.also)} key"
           f"{'' if len(written.also) == 1 else 's'} it sets with it."
           if written.also else "."))
    listing = settings_screen(app)
    if listing is None:
        _config_offer_restart(app, written.name)
        return
    # Asked once, when the list closes (`_config_open`).
    listing.written.append(written.name)
    listing.refresh_rows()


def _config_offer_restart(app: VenastineApp, key: str) -> None:
    """Ask whether to relaunch, or explain why now is not the moment.

    A RESEARCH RUN IS NOT WAITED FOR. A chat turn is seconds and queueing
    behind it is reasonable; a pipeline run is minutes to tens of minutes,
    and a restart queued behind one is a restart nobody remembers asking
    for, arriving long after the question scrolled away. The write has
    already landed either way, so nothing is lost by saying so.
    """
    def _refuse() -> None:
        app._transcript.write_system(
            "A research run is in flight, so the restart is not queued. "
            "The change is written; relaunch when the run finishes and it "
            "takes effect.")

    if app._research_is_running():
        _refuse()
        return

    def _decided(confirmed) -> None:
        if not confirmed:
            app._transcript.write_system(
                "Not restarting. It applies at your next launch.")
            return
        # RE-ASKED HERE, beside the `_busy` read it is paired with. The check
        # above runs before the modal opens; a pipeline started while it was
        # open would otherwise be caught by `_busy` -- which covers a chat
        # turn, a research run and /compact alike -- and the restart would
        # queue behind the very thing this refuses to wait for.
        if app._research_is_running():
            _refuse()
            return
        if app._busy:
            app._pending_restart = key
            app._transcript.write_system(
                "Restarting when this turn finishes. /config "
                "--cancel-restart calls it off.")
            return
        app.restart_for_config(key)

    app.push_screen(
        ConfirmScreen(
            "Restart now?",
            f"{key} is written. Values are read once at startup, so it "
            f"changes nothing until the harness restarts.\n\n"
            f"Restarting reopens this conversation where it is.",
            "Restart"),
        _decided)


def _cmd_secrets(app: "VenastineApp", args: str) -> None:
    """Manage the harness-held secret store (ROADMAP_v3 §49 slice 5a).

    `status`, `list`, `set <name>`, `delete <name>`, `lock` -- and NOTHING
    that prints a value. `security.secrets.names()` is the only accessor a
    listing surface may reach for, which is what lets this whole command be
    written without a way to show a password by accident (SS62).

    CALLBACKS, NOT `ask_secret_blocking`. A command handler runs on the UI
    THREAD, and the blocking asks marshal onto that same thread -- so
    calling one here could never ask anything. It would not deadlock, as
    this said until #221: textual refuses `call_from_thread` on the app's
    own thread with a RuntimeError at once (measured, textual 8.2.8), and
    since batch 135 the dispatcher contains a handler's exception -- so
    every `/secrets` would end in "/secrets failed", loudly, which a test
    of the command catches. `action_pick_thread` is the pattern being
    followed: push the screen, continue in its dismiss callback.

    NOT MODEL-REACHABLE, and that is a property rather than an accident:
    slash commands are typed by a human and are not tools, so nothing in a
    context window can drive this. It is the same argument
    `security/posture.py` makes for having no posture command -- the
    surface that matters is the one reachable AFTER untrusted content is
    already in the window.
    """
    # ROADMAP_v3 §79 (HD4, HD12). The store holds SSH and sudo passwords
    # for the shell tools, which a shared deployment refuses -- so a secret
    # set here has no use, and typing a password into a server every
    # visitor shares is the habit HD12 refuses for keys.
    if hosted.is_shared():
        app._transcript.write_error(
            "/secrets is off in this shared demo: it holds SSH and sudo "
            "passwords for the shell tools, which are off here, and a "
            "shared server is no place to type a password. It works in a "
            "local install and in a private single-user deployment.")
        return
    from security import secrets

    parts = args.split()
    verb = parts[0].lower() if parts else "status"
    rest = parts[1:]
    say = app._transcript.write_system
    err = app._transcript.write_error

    def with_unlocked(then) -> None:
        """Call `then()` with the store open, asking for the passphrase if
        it is not. Does nothing at all if the user declines, which is the
        declining default arriving through a callback instead of a return
        value."""
        if secrets.is_unlocked():
            then()
            return
        if not secrets.exists():
            say(f"No secrets store yet. /secrets set <name> creates one at "
                f"{secrets.store_path()}.")
            return

        def opened(answer) -> None:
            if not answer:
                say("Nothing was entered — the store is still locked.")
                return
            try:
                secrets.unlock(answer)
            except secrets.StoreUnreadable as exc:
                # `main.py`'s arm, and the same note: the ordering is
                # forced by subclassing, but what keeps the recovery text
                # away from a mistyped passphrase is that
                # `WrongPassphrase` is not a `StoreUnreadable` (batch 108).
                #
                # TWO entries rather than one string with a newline in it.
                # `_emit` renders ONE entry, and measured across `tui/`,
                # not one existing `write_error` call carries an embedded
                # newline -- so this would have been the first, on the
                # path whose docstring says it draws a single line.
                err(str(exc))
                err(secrets.recovery_hint())
                return
            except secrets.SecretsError as exc:
                err(str(exc))
                return
            then()

        app.push_screen(
            SecretScreen("Unlock the secrets store",
                         f"Stored at {secrets.store_path()}."),
            opened)

    if verb == "lock":
        say("Secrets locked." if secrets.lock("/secrets lock")
            else "The secrets store was not unlocked.")
        return

    if verb == "status":
        if not secrets.exists():
            say(f"No secrets store. It would live at {secrets.store_path()}.")
        elif secrets.is_unlocked():
            say(f"Secrets store unlocked — {len(secrets.names())} entries. "
                f"/secrets lock closes it.")
        else:
            say("Secrets store present, locked.")
        return

    if verb == "list":
        def show() -> None:
            entries = secrets.names()
            if not entries:
                say("No secrets stored.")
                return
            say("Stored secrets (names only):\n" +
                "\n".join("  " + name for name in entries))
        with_unlocked(show)
        return

    if verb == "delete":
        if not rest:
            say("Usage: /secrets delete <name>")
            return

        def remove() -> None:
            say(f"Deleted {rest[0]}." if secrets.delete(rest[0])
                else f"No secret named {rest[0]}.")
        with_unlocked(remove)
        return

    if verb == "set":
        if not rest:
            say("Usage: /secrets set <name>")
            return
        name = rest[0]

        def ask_value() -> None:
            def saved(value) -> None:
                if not value:
                    say("Nothing was entered — unchanged.")
                    return
                try:
                    secrets.put(name, value)
                except secrets.SecretsError as exc:
                    err(str(exc))
                    return
                say(f"Saved {name}.")
                offer_twin(value)

            app.push_screen(
                SecretScreen(f"Value for {name}", "", confirm_label="Save"),
                saved)

        def offer_twin(value) -> None:
            # SS58's reuse offer. A stacked host uses ONE account password
            # for the ssh login and then for `sudo -S` on the far side, and
            # typing it twice is how the two silently drift apart later.
            # They stay SEPARATE entries so rotating one is a visible edit.
            twin = secrets.twin_name(name)
            if not twin:
                return

            def answered(yes) -> None:
                if not yes:
                    return
                try:
                    secrets.put(twin, value)
                except secrets.SecretsError as exc:
                    err(str(exc))
                    return
                say(f"Saved {twin}.")

            app.push_screen(
                ConfirmScreen(
                    "Use the same value for another entry?",
                    f"Many hosts use one account password for both the "
                    f"SSH login and sudo.\n\n  {name}\n  {twin}",
                    f"Also save as {twin}"),
                answered)

        if secrets.exists():
            with_unlocked(ask_value)
            return

        def created(first) -> None:
            if not first:
                say("Nothing was entered — no store was made.")
                return
            try:
                secrets.create(first)
            except secrets.SecretsError as exc:
                err(str(exc))
                return
            ask_value()

        # Creating the store and adding the first entry are two passphrases
        # in a row, so they are two prompts with different titles rather
        # than one prompt that means different things on different runs.
        app.push_screen(
            SecretScreen(
                "Choose a master passphrase",
                "It encrypts the store. There is no recovery: if you "
                "forget it, delete the file and start again.",
                confirm_label="Create"),
            created)
        return

    say("Usage: /secrets [status|list|set <name>|delete <name>|lock]")


def _connect_policy() -> tuple:
    """`(persist, paste_allowed, where)` for `/connect` in this session.

    `persist` writes the key where provider entries are kept -- the
    encrypted store, or the file AGENT_PROVIDERS_FILE names (ROADMAP_v3
    §124); otherwise it lives in this process alone (HD5). `paste_allowed`
    is whether a typed key is accepted at all. `where` is the sentence that
    tells the person which.
    """
    import credentials

    if hosted.is_shared():
        return (False, False,
                "This shared demo keeps a connected key in this session's "
                "memory only: it is never written, and it is gone when you "
                "close the tab.")
    if credentials.using_store():
        return True, True, f"Keys are saved to {credentials.location()}."
    return True, True, f"Keys are saved to {credentials.location()} (0600)."


def _signs_in_here(preset) -> bool:
    """Whether `/connect <name>` can sign in on this install, rather than
    only take a key: OpenRouter's PKCE needs no registered app, Hugging
    Face's device code needs `hf_oauth_client_id`, each ModelScope site's
    needs a hosted bridge that holds its app's secret (HD13), and the
    ChatGPT plan's needs the person's own machine, so it is never offered
    on a hosted deployment of either kind (§83, CG1)."""
    if preset.sign_in == "huggingface":
        return bool(config.HF_OAUTH_CLIENT_ID)
    if preset.sign_in == "chatgpt":
        return not hosted.is_hosted()
    if preset.sign_in in hosted.BRIDGE_SIGN_IN_NAMES:
        return hosted.bridge_signs_in(preset.sign_in)
    return preset.sign_in is not None


# The banner's last line on either kind of hosted deployment (batch 197,
# the owner's request and wording). A local install says nothing of it.
# Written in the `invite` role (batch 199): bold, in the theme's success
# colour, with the address ctrl+clickable.
_STAR_LINE = ("Like it? Star the repo on GitHub to support its development: "
              "https://github.com/YahyaHammad/Venastine-Research-Harness")


def _shared_offers() -> list:
    """The presets a shared deployment offers: the ones that sign in here,
    because it takes no pasted key (HD5)."""
    return [p for p in model_connect.PRESETS.values() if _signs_in_here(p)]


_REVOKE_PAGES = {
    "huggingface": "https://huggingface.co/settings/connected-applications",
    "openrouter": "https://openrouter.ai/keys",
    # ModelScope's own route for it is labelled "OAuth互联应用" (OAuth
    # connected apps), read from its page bundle and confirmed by the owner
    # as where a user removes an app they authorized, 2026-10-22. Both
    # sites serve the same bundle (read 2026-10-26), so .cn's is the same
    # route on its own host.
    "modelscope": "https://www.modelscope.ai/my/settings/apps",
    "modelscope-cn": "https://www.modelscope.cn/my/settings/apps",
    # §83. OpenAI's page says the app is disconnected "in ChatGPT
    # Settings". The settings pages live under /settings -- the usage page
    # the owner read in slice 0 is /settings/usage -- but which tab lists
    # connected apps was not measured, so this is the settings root, not a
    # guessed tab.
    "chatgpt": "https://chatgpt.com/settings",
}

# Where a key for a provider with no sign-in CAN go (§79 HD12): a copy the
# person owns, never a shared demo. The steps are Hugging Face's own: a
# duplicate is private by default, its dialog takes variables, and a free
# account must pick ZeroGPU there because CPU Basic needs a paid plan.
# The install is the README's GitHub installers, the landing page's too
# (batch 209): they need no npm and install `main` as it is.
_OWN_COPY = ("install the harness (curl -fsSL https://raw.githubusercontent.com"
             "/YahyaHammad/Venastine-Research-Harness/main/install.sh | bash, "
             "or in Windows PowerShell irm https://raw.githubusercontent.com"
             "/YahyaHammad/Venastine-Research-Harness/main/install.ps1 | iex), "
             "or duplicate this Space on Hugging Face (its menu → Duplicate this "
             "Space; keep it private, pick ZeroGPU on a free account) with "
             "the variable VENASTINE_SINGLE_USER=1, where /connect takes keys")


def _hosted_banner() -> list:
    """What a hosted session says before anything is typed (§79, HD4).

    Nothing for a local install. A shared deployment says the session is
    temporary, how to connect a model, where the key lives and where to
    revoke it, because a sign-in hands this server a credential and the
    person deserves to know what happens to it.
    """
    if not hosted.is_hosted():
        return []
    if hosted.is_shared():
        # Only what works HERE: a deployment without hf_oauth_client_id
        # cannot sign anyone in to Hugging Face, and this demo takes no
        # pasted token, so naming /connect huggingface would be a dead end.
        offers = _shared_offers()
        commands = " or ".join(f"/connect {p.name}" for p in offers)
        revoke = " or ".join(_REVOKE_PAGES[p.sign_in] for p in offers)
        lines = [
            "This is a shared demo of the Venastine Research Harness. Nothing "
            "here is kept: the session ends when you close the tab.",
            f"Connect a model with {commands} (signing in on the provider's "
            f"own page). The key stays in this session's memory and is never "
            f"written; you can revoke it afterwards at {revoke}.",
            "Shell and file tools are off here. Install the harness, or run a "
            "private copy, for the full set.",
        ]
    else:
        lines = [
            "Private single-user deployment: /connect takes a sign-in or a "
            "key, and what you make lives in this container until it "
            "restarts.",
        ]
    if not model_connect.connected_providers():
        lines.append("No model is connected yet. Type /connect to choose one.")
    lines.append(_STAR_LINE)
    return lines


def _connect_rows(argument: str) -> list:
    """The panel's offers after `/connect `: the presets, then `custom`."""
    typed = argument.lstrip().lower()
    if " " in typed:
        return []
    shared = hosted.is_shared()
    presets = _shared_offers() if shared else model_connect.PRESETS.values()
    rows = [SlashCommand(f"connect {p.name}", p.label, _cmd_connect)
            for p in presets if p.name.startswith(typed)]
    extras = [("cancel", "stop waiting for a sign-in")]
    if not shared:  # `custom` asks for a key, which a shared demo refuses
        extras.insert(0, ("custom", "any OpenAI-compatible endpoint: "
                                    "custom <NAME> <url>"))
    for extra, summary in extras:
        if extra.startswith(typed):
            rows.append(SlashCommand(f"connect {extra}", summary, _cmd_connect))
    return rows


def _cmd_connect(app: "VenastineApp", args: str) -> None:
    """Connect a model provider without editing providers.json (ROADMAP_v3
    §79, HD5).

    `/connect` lists what can be connected; `/connect <name>` signs in where
    the provider offers it (Hugging Face, OpenRouter) and otherwise asks for
    a key; `--key` asks for a key even where a sign-in exists; `/connect
    custom <NAME> <url>` connects any OpenAI-compatible endpoint; and
    `/connect cancel` stops a sign-in that is waiting.

    CALLBACKS AND WORKERS, NOT BLOCKING ASKS, for `/secrets`' reason: a
    command handler runs on the UI thread, which is the thread that would
    have to draw the answer. The network halves -- starting a device code,
    waiting for it, trading a code for a key -- run in a worker and come
    back as messages.

    NOT MODEL-REACHABLE, which is the property that lets it hold a key at
    all: slash commands are typed by a person, and nothing in a context
    window can drive one.
    """
    say = app._transcript.write_system
    err = app._transcript.write_error
    _persist, paste_allowed, where = _connect_policy()
    parts = args.split()

    if not parts:
        connected = model_connect.connected_providers()
        # A shared demo lists only what signs in there (HD5): every other
        # row would end in "does not take pasted keys".
        presets = (_shared_offers() if not paste_allowed
                   else list(model_connect.PRESETS.values()))
        width = max([len(p.name) for p in presets] + [len("custom")])
        lines = ["Connect a model — /connect <name>:"]
        for preset in presets:
            if preset.sign_in == "chatgpt":
                # CG8's words for starting it; it has no key to paste.
                how = ("Continue with ChatGPT" if _signs_in_here(preset)
                       else "local installs only")
            elif not paste_allowed:
                how = "sign in"
            elif _signs_in_here(preset):
                how = "sign in, or --key"
            else:
                how = "paste a key"
            mark = "  (connected)" if preset.provider in connected else ""
            lines.append(f"  {preset.name.ljust(width)}  {preset.label} — "
                         f"{how}{mark}")
        if paste_allowed:
            lines.append(f"  {'custom'.ljust(width)}  /connect custom <NAME> "
                         f"<url> — any OpenAI-compatible endpoint")
        else:
            lines.append("Other providers need a key, which this shared demo "
                         f"does not take. To use one, {_OWN_COPY}.")
        say("\n".join(lines))
        say(where)
        return

    verb = parts[0].lower()
    if verb == "cancel":
        say("Stopped waiting for the sign-in." if app.stop_connect_wait()
            else "No sign-in is waiting.")
        return

    if app.refuse_if_occupied("connect a model"):
        return
    if app._connect_wait is not None:
        err("A sign-in is already waiting for approval. /connect cancel "
            "stops it.")
        return

    if verb == "custom":
        if len(parts) != 3:
            err("Usage: /connect custom <NAME> <url>")
            return
        try:
            preset = model_connect.custom_preset(parts[1], parts[2])
        except model_connect.ConnectError as exc:
            err(str(exc))
            return
        _ask_connect_key(app, preset, paste_allowed, where)
        return

    preset = model_connect.PRESETS.get(verb)
    if preset is None:
        err(f"Unknown provider {parts[0]!r}. /connect lists the choices.")
        return
    flags = {p.lower() for p in parts[1:]}
    if flags - {"--key"}:
        err(f"Usage: /connect {preset.name} [--key]")
        return

    if preset.sign_in == "chatgpt":
        if "--key" in flags:
            err("The ChatGPT plan has no key: it signs in. For an OpenAI API "
                "key, /connect openai --key.")
            return
        if not _signs_in_here(preset):
            from core import chatgpt_auth

            err(chatgpt_auth.LOCAL_ONLY)
            return
        _connect_chatgpt(app, preset)
        return

    if preset.sign_in in hosted.BRIDGE_SIGN_IN_NAMES and "--key" not in flags:
        # Completed by the bridge, where there is one that can (HD13);
        # everywhere else ModelScope is a pasted key, as it always was.
        if _signs_in_here(preset):
            _sign_in_through_bridge(app, preset)
            return
    elif preset.sign_in and "--key" not in flags:
        if preset.sign_in == "openrouter":
            _sign_in_openrouter(app, preset)
            return
        if config.HF_OAUTH_CLIENT_ID:
            _sign_in_huggingface(app, preset)
            return
        if not paste_allowed:
            # One sentence, not the token fallback followed by its refusal.
            err("Hugging Face sign-in is not set up on this deployment (it "
                "needs an OAuth app's client id), and this shared demo does "
                "not take pasted tokens. /connect openrouter signs in "
                "instead.")
            return
        say("Hugging Face sign-in is not set up in this install "
            "(hf_oauth_client_id is empty), so a token it is.")
    _ask_connect_key(app, preset, paste_allowed, where)


def _ask_connect_key(app: "VenastineApp", preset, paste_allowed: bool,
                     where: str) -> None:
    if not paste_allowed:
        # HD12: not for want of a safe place in memory -- a sign-in's key is
        # held exactly that way -- but because a pasted key is the account's
        # own, unbounded and unexpiring, handed to a server the person cannot
        # inspect, on a page anyone can copy to look the same.
        offers = " or ".join(f"/connect {p.name}" for p in _shared_offers())
        app._transcript.write_error(
            "This shared demo does not take pasted keys: a key typed here "
            "would be held by a server you cannot inspect, behind a page "
            "anyone can copy to look exactly like this one. "
            + (f"Sign in instead with {offers}. " if offers else "")
            + f"To use {preset.label} with a key, {_OWN_COPY}.")
        return
    body = f"Create one at {preset.key_url}. " if preset.key_url else ""

    def answered(raw) -> None:
        if raw is None:
            app._transcript.write_system("Nothing was connected.")
            return
        try:
            key = model_connect.clean_key(raw)
        except model_connect.ConnectError as exc:
            app._transcript.write_error(str(exc))
            return
        _finish_connect(app, preset, key)

    app.push_screen(SecretScreen(f"{preset.label} API key", body + where,
                                 confirm_label="Connect"), answered)


def _sign_in_openrouter(app: "VenastineApp", preset) -> None:
    """PKCE with the code shown on OpenRouter's own page (HD5).

    The verifier lives in this closure and nowhere else, so it reaches the
    exchange and no log, screen or file on the way.
    """
    start = model_connect.openrouter_start()
    app._transcript.write_system(
        f"Sign in to OpenRouter: {start.url} — it shows a code; paste it "
        f"here. The key it makes is yours, labelled "
        f"\"{model_connect.OPENROUTER_KEY_LABEL}\", and you can delete it at "
        f"https://openrouter.ai/keys.")
    app._transcript.open_url(start.url)

    def answered(code) -> None:
        if not code:
            app._transcript.write_system("Nothing was connected.")
            return

        def work() -> None:
            try:
                key = model_connect.openrouter_exchange(code, start.verifier)
            except model_connect.ConnectError as exc:
                app.post_message(ConnectFinished(preset, None, str(exc)))
                return
            except Exception as exc:  # noqa: BLE001 -- reported, never fatal
                app.post_message(ConnectFinished(
                    preset, None, f"OpenRouter sign-in failed: "
                                  f"{type(exc).__name__}."))
                return
            app.post_message(ConnectFinished(preset, key, None))

        app.run_worker(work, thread=True, exit_on_error=False,
                       name="connect")

    app.push_screen(SecretScreen(
        "Paste the code OpenRouter showed you",
        f"If no page opened: {start.url}", confirm_label="Connect"), answered)


def _sign_in_huggingface(app: "VenastineApp", preset) -> None:
    """The device code flow, in a worker that waits for approval (HD5).

    The token arrives from Hugging Face straight into this process: it is
    never typed, so it never crosses the keyboard or a browser connection.
    """
    client_id = config.HF_OAUTH_CLIENT_ID
    stop = threading.Event()
    app._connect_wait = stop

    def work() -> None:
        try:
            code = model_connect.hf_device_start(client_id)
            app.post_message(ConnectCodeReady(
                code.user_code, code.open_url, code.expires_in))
            token = model_connect.hf_device_poll(client_id, code,
                                                 wait=stop.wait)
        except model_connect.ConnectCancelled:
            return
        except model_connect.ConnectError as exc:
            app.post_message(ConnectFinished(preset, None, str(exc)))
            return
        except Exception as exc:  # noqa: BLE001 -- reported, never fatal
            app.post_message(ConnectFinished(
                preset, None, f"Hugging Face sign-in failed: "
                              f"{type(exc).__name__}."))
            return
        app.post_message(ConnectFinished(preset, token, None))

    app.run_worker(work, thread=True, exit_on_error=False, name="connect")


# ---- ROADMAP_v3 §83: the ChatGPT plan ---------------------------------------

# OpenAI's words for the indicator and its link (CG8), and the one action the
# header's link runs (CG19). Constants: nothing else reaches that markup.
_USING_PLAN = "Using ChatGPT plan"
_MANAGE_USAGE_MARKUP = "[@click=app.manage_usage]Manage usage[/]"
# ROADMAP_v3 §57 (SM10). Where the header's subagents part starts: written
# by refresh_status and split on by format_title, so one constant.
_SUBAGENTS_SEPARATOR = " · subagents: "
# CG1's sentence is core.chatgpt_auth.LOCAL_ONLY since batch 195, so the
# launch warning in credentials.py can say it too.
# The paste prompt's dismissal when the sign-in closes it itself -- the
# browser came back on its own -- and never a person's answer.
_AUTO_DISMISS = object()


class _ChatgptSignIn:
    """`_connect_wait` for a ChatGPT-plan sign-in (§83, CG5).

    Two answers can arrive, the listener's and an address the person
    pastes, and both reach the UI thread, which takes the first (`claimed`)
    and ignores the other. Setting it -- `/connect cancel`, the app closing
    -- closes the listener, including one still being opened.
    """

    def __init__(self, preset) -> None:
        self.preset = preset
        self.sign_in = None
        self.screen = None
        self.claimed = False
        self.stopped = threading.Event()
        # The saved account it signs in to again, as the picker named it;
        # empty for another account (§137, MA2).
        self.label = ""
        self._lock = threading.Lock()

    def attach(self, sign_in) -> bool:
        """Adopt the started sign-in; False, and closed, if already set."""
        with self._lock:
            if self.stopped.is_set():
                sign_in.close()
                return False
            self.sign_in = sign_in
            return True

    def set(self) -> None:
        with self._lock:
            self.stopped.set()
            if self.sign_in is not None:
                self.sign_in.close()


def _connect_chatgpt(app: "VenastineApp", preset) -> None:
    """`/connect chatgpt`: a first account signs in; with any saved, the
    picker (ROADMAP_v3 §137, MA3, the owner's choice).

    Picking another signed-in account switches this window to it at once,
    and a new window starts on it too. Picking a signed-out one, or this
    window's own, signs in to that account again -- which is how a sign-in
    that did not share the plan is asked again -- and it becomes active
    only once OpenAI's answer is checked. "Add another account" registers
    one more. No other window's account changes (MA4).
    """
    from core import chatgpt_auth

    try:
        saved = chatgpt_auth.accounts()
    except model_connect.ConnectError as exc:
        app._transcript.write_error(str(exc))
        return
    if not saved:
        _sign_in_chatgpt(app, preset)
        return
    by_id = {row.account: row for row in saved}

    def state(row) -> str:
        if row.signed_in and row.here:
            return "in use in this window"
        return "signed in" if row.signed_in else "signed out"

    def chosen(value) -> None:
        if value is None:
            app._transcript.write_system("Nothing was changed.")
            return
        if value is NEW_ACCOUNT:
            _sign_in_chatgpt(app, preset)
            return
        row = by_id.get(value)
        if row is None:
            return
        if row.here or not row.signed_in:
            _sign_in_chatgpt(app, preset, account=row.account,
                             label=row.label)
            return
        try:
            chatgpt_auth.use(row.account)
        except model_connect.ConnectError as exc:
            app._transcript.write_error(str(exc))
            return
        app._transcript.write_system(
            f"This window now uses the ChatGPT plan as {row.label}, and a new "
            f"window starts on it. Other open windows keep their account.")
        app.refresh_status()

    app.push_screen(AccountPickerScreen(
        [(row.account, f"{row.label} — {state(row)}") for row in saved]),
        chosen)


def _sign_in_chatgpt(app: "VenastineApp", preset, *,
                     account: "str | None" = None, label: str = "") -> None:
    """Sign in to the ChatGPT plan (§83 slice 1; CG5, CG8, CG11), as a
    saved `account` again, or as one more (§137, MA2).

    OpenAI's redirect comes back to a one-shot listener on 127.0.0.1, and
    the paste prompt is up from the start for a browser on another machine;
    it closes by itself when the listener answers. Discovery, the exchange
    and the ID token check run in workers. The tokens go from OpenAI to the
    token file and nowhere else -- not the transcript, not the log, not the
    keyboard.
    """
    from core import chatgpt_auth

    wait = _ChatgptSignIn(preset)
    wait.label = label
    app._connect_wait = wait
    app._transcript.write_system("Continue with ChatGPT: asking OpenAI where "
                                 "to sign in…")

    def work() -> None:
        try:
            sign_in = chatgpt_auth.start(account=account)
        except model_connect.ConnectError as exc:
            app.post_message(ChatgptAnswered(wait, str(exc)))
            return
        except Exception as exc:  # noqa: BLE001 -- reported, never fatal
            app.post_message(ChatgptAnswered(
                wait, f"ChatGPT sign-in failed: {type(exc).__name__}."))
            return
        if not wait.attach(sign_in):
            return
        app.call_from_thread(_chatgpt_prompt, app, wait)
        deadline = monotonic() + chatgpt_auth.SIGN_IN_WAIT_S
        while not wait.stopped.is_set():
            params = sign_in.wait(0.25)
            if params is not None:
                app.post_message(ChatgptAnswered(wait, params))
                return
            if monotonic() >= deadline:
                app.post_message(ChatgptAnswered(wait, None))
                return

    app.run_worker(work, thread=True, exit_on_error=False, name="connect")


def _chatgpt_prompt(app: "VenastineApp", wait: _ChatgptSignIn) -> None:
    from core import chatgpt_auth

    if app._connect_wait is not wait:
        return
    url = wait.sign_in.url
    who = (f" Sign in as {wait.label}: another account is refused here, and "
           f"/connect chatgpt adds one." if wait.label else "")
    app._transcript.write_system(
        f"Continue with ChatGPT: {url} — approve sharing your ChatGPT plan "
        f"with \"{chatgpt_auth.AGENT_NAME}\", and this finishes by itself "
        f"when the page comes back. If your browser is on another machine, "
        f"paste the address it ended on instead. /connect cancel stops "
        f"waiting.{who}")
    app._transcript.open_url(url)
    _chatgpt_ask_paste(app, wait)


def _chatgpt_ask_paste(app: "VenastineApp", wait: _ChatgptSignIn) -> None:
    from core import chatgpt_auth

    def answered(value) -> None:
        if value is _AUTO_DISMISS or app._connect_wait is not wait \
                or wait.claimed:
            return
        wait.screen = None
        if not value:
            app.stop_connect_wait()
            app._transcript.write_system("Nothing was connected.")
            return
        try:
            params = chatgpt_auth.pasted_params(wait.sign_in, value)
        except model_connect.ConnectError as exc:
            app._transcript.write_error(str(exc))
            _chatgpt_ask_paste(app, wait)
            return
        _chatgpt_complete(app, wait, params)

    wait.screen = SecretScreen(
        "Paste the address your browser ended on",
        f"This closes by itself when the browser comes back here. Only if "
        f"your browser is on another machine: paste the address it ended "
        f"on, which starts {wait.sign_in.redirect_uri}",
        confirm_label="Connect")
    app.push_screen(wait.screen, answered)


def _chatgpt_answered(app: "VenastineApp", wait: _ChatgptSignIn,
                      params) -> None:
    """The listener's answer, a timeout (None), or a start that failed (a
    sentence); first come, and only for the sign-in still waiting."""
    if app._connect_wait is not wait or wait.claimed:
        return
    if wait.screen is not None and app.screen is wait.screen:
        wait.screen.dismiss(_AUTO_DISMISS)
    wait.screen = None
    if params is None or isinstance(params, str):
        app.stop_connect_wait()
        app._transcript.write_error(
            params or "No answer came back from OpenAI within 10 minutes, "
                      "so nothing was connected. /connect chatgpt starts "
                      "again.")
        return
    _chatgpt_complete(app, wait, params)


def _chatgpt_complete(app: "VenastineApp", wait: _ChatgptSignIn,
                      params: dict) -> None:
    from core import chatgpt_auth

    wait.claimed = True
    wait.stopped.set()
    sign_in, preset = wait.sign_in, wait.preset

    def work() -> None:
        try:
            done = chatgpt_auth.complete(sign_in, params)
        except model_connect.ConnectError as exc:
            app.post_message(ConnectFinished(preset, None, str(exc)))
        except Exception as exc:  # noqa: BLE001 -- reported, never fatal
            app.post_message(ConnectFinished(
                preset, None, f"ChatGPT sign-in failed: "
                              f"{type(exc).__name__}."))
        else:
            app.post_message(ConnectFinished(preset, done, None))
        finally:
            sign_in.close()

    app.run_worker(work, thread=True, exit_on_error=False, name="connect")


def _finish_chatgpt(app: "VenastineApp", done) -> None:
    """Write CHATGPT's keyless entry, say how the sign-in ended, and show
    CG8's notice once (§83).

    The entry (CG20) is what `/model CHATGPT` and the launch restore read.
    No `/model` switch follows, which is `_finish_connect`'s rule for a
    preset naming no default model: the plan's roster is OpenAI's and
    changes, so the person names the model.
    """
    import credentials
    import provider_store
    from core import chatgpt_auth

    try:
        model_connect.store_chatgpt_entry()
    except (OSError, ValueError, provider_store.StoreError) as exc:
        # StoreError since batch 329, as `_finish_connect` catches it: a
        # store this session could not open (KS5) fails the write that way.
        app._transcript.write_error(
            f"Signed in, but could not record CHATGPT in "
            f"{credentials.location()}: {exc}")
        return
    if done.plan_usage:
        app._transcript.write_system(
            f"Connected the ChatGPT plan as CHATGPT, signed in as "
            f"{done.label}; this window uses it, and a new window starts on "
            f"it. Choose a model: /model CHATGPT <name>. /disconnect chatgpt "
            f"signs out, and /connect chatgpt picks or adds an account.")
    else:
        app._transcript.write_error(
            "OpenAI signed you in but did not share the ChatGPT plan, so "
            "nothing will use it. /connect chatgpt again and allow the plan, "
            "or /disconnect chatgpt.")
    if app.setup is not None and done.plan_usage:
        app.setup.connected("CHATGPT")
    if done.notice_due:
        def acknowledged(_result) -> None:
            try:
                chatgpt_auth.mark_notice_shown()
            except (OSError, model_connect.ConnectError):
                pass  # shown again at the next sign-in, which is harmless

        app.push_screen(NoticeScreen(
            "You're using your ChatGPT plan",
            f"Eligible AI requests from {chatgpt_auth.AGENT_NAME} use your "
            f"ChatGPT plan and count toward its usage. You can see and "
            f"manage that usage in ChatGPT's settings: "
            f"{chatgpt_auth.USAGE_URL}"), acknowledged)
    app.refresh_status()


# How long the bridge may take to trade a pasted code for a token.
_BRIDGE_ANSWER_S = 60


class _BridgeSignIn:
    """`_connect_wait` for a sign-in the bridge completes (HD13).

    `request` is this sign-in's own id: the bridge echoes it, and an answer
    carrying any other is ignored, so a packet about some earlier or other
    sign-in can never connect a key. Setting it -- `/connect cancel`, the
    app closing -- tells the bridge to drop the flow.
    """

    def __init__(self, app: "VenastineApp", preset) -> None:
        self.app = app
        self.preset = preset
        self.request = uuid4().hex
        self.url = ""
        self.timer = None

    def matches(self, request) -> bool:
        return self.app._connect_wait is self and request == self.request

    def stop_timer(self) -> None:
        if self.timer is not None:
            self.timer.stop()
            self.timer = None

    def set(self) -> None:
        self.stop_timer()
        try:
            hosted_driver.send_to_bridge(self.app, {
                "type": "venastine_sign_in_cancel", "id": self.request})
        except OSError:
            pass  # the bridge has gone; so has the flow


def _sign_in_through_bridge(app: "VenastineApp", preset) -> None:
    """A ModelScope site's sign-in, which the bridge completes (HD13).

    The bridge holds the app's client secret and makes the trade; this
    session asks it to start, shows the site's consent page, and hands
    back the code the page after it showed. The token then comes from the
    bridge straight into this process, kept exactly as a pasted one would
    be (HD5).
    """
    wait = _BridgeSignIn(app, preset)
    if not hosted_driver.send_to_bridge(app, {
            "type": "venastine_sign_in", "provider": preset.sign_in,
            "id": wait.request}):
        app._transcript.write_error(
            f"{preset.label} sign-in is completed by this deployment's "
            f"bridge, and this session is not running under one.")
        return
    app._connect_wait = wait


def _ask_bridge_code(app: "VenastineApp", wait: _BridgeSignIn) -> None:
    def answered(code) -> None:
        if app._connect_wait is not wait:
            return
        code = (code or "").strip()
        if not code:
            app.stop_connect_wait()
            app._transcript.write_system("Nothing was connected.")
            return
        hosted_driver.send_to_bridge(app, {
            "type": "venastine_sign_in_code", "id": wait.request,
            "code": code})
        wait.stop_timer()
        wait.timer = app.set_timer(_BRIDGE_ANSWER_S,
                                   lambda: _bridge_unanswered(app, wait))

    app.push_screen(SecretScreen(
        "Paste the code the sign-in page showed you",
        f"If no page opened: {wait.url}", confirm_label="Connect"), answered)


def _bridge_unanswered(app: "VenastineApp", wait: _BridgeSignIn) -> None:
    if app._connect_wait is wait:
        app.stop_connect_wait()
        app._transcript.write_error(
            f"The sign-in did not answer within a minute, so nothing was "
            f"connected. Run /connect {wait.preset.name} again.")


def _finish_connect(app: "VenastineApp", preset, key: str) -> None:
    """Store `key`, say so, and move to the preset's model when it names one.

    The `/model` switch is the existing command, not a copy of it, so the
    unknown-provider check, the remembered pair and the effort revalidation
    all happen exactly as they do when the switch is typed.
    """
    import provider_store

    persist, _paste_allowed, _where = _connect_policy()
    try:
        model_connect.store(preset, key, persist=persist)
    except (OSError, ValueError, provider_store.StoreError) as exc:
        app._transcript.write_error(f"Could not save the key: {exc}")
        return
    import credentials

    kept = (f"saved to {credentials.location()}" if persist
            else "kept in this session only")
    app._transcript.write_system(
        f"Connected {preset.label} as {preset.provider} ({kept}).")
    if app.setup is not None:
        # §178: the setup asks for the model next, and writes it at its end.
        app.setup.connected(preset.provider, preset.default_model or "")
        app.refresh_status()
        return
    if preset.default_model:
        _cmd_model(app, f"{preset.provider} {preset.default_model}")
    elif app.provider_name != preset.provider:
        app._transcript.write_system(
            f"Choose a model: /model {preset.provider} <name>.")
    # A hosted header moves from "no model connected" to "no model chosen"
    # when the preset names no model; after /model it is the pair again.
    app.refresh_status()


# ---- ROADMAP_v3 §83: /disconnect ---------------------------------------------

def _preset_for(provider: str):
    return next((p for p in model_connect.PRESETS.values()
                 if p.provider == provider), None)


def _disconnect_name(provider: str) -> str:
    """What `/disconnect` takes for `provider`: its preset's name, else the
    provider's own name in lower case (a custom endpoint)."""
    preset = _preset_for(provider)
    return preset.name if preset else provider.lower()


def _revoke_where(provider: str) -> str:
    """Where the person can revoke what the harness only forgets: the
    sign-in's page and the key page, whichever exist, as one clause."""
    preset = _preset_for(provider)
    if preset is None:
        return ""
    pages = []
    if preset.sign_in and preset.sign_in in _REVOKE_PAGES:
        pages.append(_REVOKE_PAGES[preset.sign_in])
    if preset.key_url and preset.key_url not in pages:
        pages.append(preset.key_url)
    return " or ".join(pages)


def _disconnect_rows(argument: str) -> list:
    """The panel's offers after `/disconnect `: what is connected now."""
    typed = argument.lstrip().lower()
    if " " in typed:
        return []
    rows = []
    for provider in sorted(model_connect.connected_providers()):
        name = _disconnect_name(provider)
        preset = _preset_for(provider)
        if name.startswith(typed):
            rows.append(SlashCommand(
                f"disconnect {name}",
                preset.label if preset else f"{provider} (custom)",
                _cmd_disconnect))
    return rows


def _cmd_disconnect(app: "VenastineApp", args: str) -> None:
    """Remove a provider's stored credential, or sign out of one
    (ROADMAP_v3 §83; CG9, CG12-CG15).

    `/disconnect` lists what is connected; `/disconnect <name>` asks, then
    removes it. A key is BLANKED, not deleted -- the entry's URL and flags
    stay, so a later `/connect` comes back to the same entry (CG13). The
    ChatGPT plan is signed out: its refresh token revoked at OpenAI, its
    tokens deleted, its registration kept unless `--forget` (CG9, CG12).

    THE PROVIDER IN USE CAN GO (CG15). Nothing switches behind the person's
    back; the confirmation and the result both say the next message needs
    `/model` or `/connect` first.

    A key the harness forgets still works wherever else it was copied, so
    the result names where to revoke it; only the ChatGPT plan's is revoked
    from here, because only OpenAI offers that to an app.
    """
    import credentials
    from core import chatgpt_auth

    say = app._transcript.write_system
    err = app._transcript.write_error
    parts = args.split()
    flags = {p.lower() for p in parts if p.startswith("--")}
    names = [p for p in parts if not p.startswith("--")]
    connected = model_connect.connected_providers()

    if not names:
        if flags:
            err("Usage: /disconnect <name> [--forget]")
            return
        if not connected:
            say("Nothing is connected. /connect connects a provider.")
            return
        lines = ["Connected — /disconnect <name> removes one:"]
        for provider in sorted(connected):
            preset = _preset_for(provider)
            label = preset.label if preset else f"{provider} (custom)"
            lines.append(f"  {_disconnect_name(provider)}  {label}")
        say("\n".join(lines))
        return
    if len(names) != 1 or flags - {"--forget"}:
        err("Usage: /disconnect <name> [--forget]")
        return

    if app.refuse_if_occupied("disconnect a provider"):
        return
    if app._connect_wait is not None:
        err("A sign-in is waiting. /connect cancel stops it first.")
        return

    preset = model_connect.PRESETS.get(names[0].lower())
    provider = preset.provider if preset else names[0].upper()
    forget = "--forget" in flags
    if forget and provider != "CHATGPT":
        err("--forget is for chatgpt only: it removes a ChatGPT account from "
            "this install.")
        return
    in_use = (" It is the provider this session is using, so the next "
              "message needs /model or /connect first."
              if app.provider_name == provider else "")

    if provider == "CHATGPT":
        state = chatgpt_auth.status()
        if not state.signed_in and not (forget and state.registered):
            err("The ChatGPT plan is not signed in in this window."
                + (" Its account stays saved; /disconnect chatgpt --forget "
                   "removes it." if state.registered else ""))
            return
        whose = f" as {state.email}" if state.email else ""
        title = "Sign out of the ChatGPT plan?"
        body = (f"This revokes this window's sign-in{whose} at OpenAI and "
                f"deletes its tokens from {chatgpt_auth.auth_path()}."
                if state.signed_in else "There is no sign-in to revoke.")
        body += _registration_clause(forget)
        confirm = "Sign out"
    else:
        if provider not in connected:
            err(f"{provider} has no stored key to remove. /disconnect lists "
                f"what is connected.")
            return
        label = preset.label if preset else provider
        title = f"Remove the {label} key?"
        where = _revoke_where(provider)
        body = (f"This blanks {provider}'s API_KEY in "
                f"{credentials.location()}; "
                f"its other settings stay for a later /connect. The key "
                f"itself still works anywhere else it was copied"
                + (f" until you revoke it at {where}." if where else "."))
        confirm = "Remove"

    def decided(yes: bool) -> None:
        if not yes:
            say("Nothing was disconnected.")
            return
        if provider == "CHATGPT":
            def work() -> None:
                try:
                    confirmed = chatgpt_auth.sign_out(forget=forget)
                except model_connect.ConnectError as exc:
                    app.post_message(DisconnectFinished(provider, None,
                                                        forget, str(exc)))
                    return
                except Exception as exc:  # noqa: BLE001 -- reported
                    app.post_message(DisconnectFinished(
                        provider, None, forget,
                        f"Signing out failed: {type(exc).__name__}."))
                    return
                app.post_message(DisconnectFinished(provider, confirmed,
                                                    forget, None))

            app.run_worker(work, thread=True, exit_on_error=False,
                           name="disconnect")
            return
        import credentials
        import provider_store
        from core.client import forget_client

        try:
            kept = credentials.forget_key(provider)
        except provider_store.StoreError as exc:
            err(f"Could not remove {provider}'s key: {exc}")
            return
        forget_client(provider)
        if kept is None:
            err(f"{provider} had no stored key to remove.")
            return
        where = _revoke_where(provider)
        say(f"Removed {provider}'s key"
            + (" from this session." if kept == "session"
               else f" from {credentials.location()}.")
            + (f" Revoke the key itself at {where}." if where else ""))
        if in_use:
            err(f"{provider} is this session's provider: /model or /connect "
                f"before the next message.")
        app.refresh_status()

    app.push_screen(ConfirmScreen(title, body + in_use, confirm), decided)


def _registration_clause(forget: bool) -> str:
    """What a ChatGPT sign-out does to this install's registration, said
    the same way before and after (§83, CG12 as amended in batch 185).

    The owner's live check found plain `/disconnect chatgpt` and `--forget`
    indistinguishable on screen: both sign out, and the difference only
    shows at the NEXT sign-in, which nothing said. So both forms now say
    what happens to the registration, not only the one that drops it.
    """
    if forget:
        return (" The account is removed from this install as well, so "
                "signing in to it again registers it afresh and shows the "
                "first-sign-in notice again; any other saved account stays. "
                "OpenAI keeps its own record of the app either way.")
    return (" The account stays saved, as OpenAI asks, so /connect chatgpt "
            "lists it and signing in to it again reuses its registration, "
            "without the first-sign-in notice; --forget would remove it too.")


def _finish_disconnect(app: "VenastineApp", message: DisconnectFinished) -> None:
    from core import chatgpt_auth

    if message.error is not None:
        app._transcript.write_error(message.error)
        return
    forgot = _registration_clause(message.forgot)
    if message.confirmed is True:
        app._transcript.write_system(
            "Signed out of the ChatGPT plan: OpenAI revoked the sign-in and "
            "its tokens are deleted." + forgot)
    elif message.confirmed is False:
        app._transcript.write_error(
            "Signed out here: the tokens are deleted, but OpenAI did not "
            f"confirm the revocation. Remove \"{chatgpt_auth.AGENT_NAME}\" "
            f"where ChatGPT's settings list your connected apps "
            f"({_REVOKE_PAGES['chatgpt']})." + forgot)
    else:
        app._transcript.write_system("The ChatGPT plan was not signed in."
                                     + forgot)
    if app.provider_name == message.provider:
        app._transcript.write_error(
            f"{message.provider} is this session's provider: /model or "
            f"/connect before the next message.")
    app.refresh_status()


# ---- ROADMAP_v3 §125: /providers ---------------------------------------------

def _provider_row(name: str, entry: dict, session_only: bool) -> str:
    """One picker row: the name, where it points and whether a key is held.

    Never the key. `has_key` is what a store that is not open this session
    says instead of a key (§124, KS5).
    """
    import provider_store

    if session_only:
        held = "this session only"
    elif entry.get("API_KEY") or entry.get("has_key"):
        held = "key held"
    elif entry.get(provider_store.KEY_UNREADABLE):
        # ROADMAP_v3 §130 (PL1).
        held = "key does not decrypt"
    elif name == "CHATGPT":
        held = "signs in, no key"
    else:
        held = "no key"
    url = entry.get("API_URL") or "its own SDK"
    return f"{name}  --  {url}  --  {held}"


def _cmd_providers(app: "VenastineApp", args: str) -> None:
    """Add, edit or remove a model provider in the TUI (ROADMAP_v3 §125).

    A picker of every configured provider and a "New provider" row; then
    one form for the chosen one (PE2): its base URL, its key (masked; empty
    keeps the stored one), and the flags that decide what the harness sends
    it. Saving writes where provider entries are kept -- the encrypted
    store, or the file AGENT_PROVIDERS_FILE names (§124) -- and forgets the
    cached client, so the next request uses it: no restart (PE3).

    NOT MODEL-REACHABLE, /connect's property: a slash command is typed by a
    person, and nothing in a context window can drive one.
    """
    err = app._transcript.write_error
    if args.strip():
        err("Usage: /providers")
        return
    if hosted.is_shared():
        # PE5: HD5 writes no key here, so there is nothing to edit.
        err("This shared demo keeps a connected provider in this session's "
            "memory only and edits none: /connect connects one.")
        return
    if app.refuse_if_occupied("edit providers"):
        return
    import credentials

    providers = credentials.load_provider_data()
    session_only = credentials.session_provider_names()
    rows = [(name, _provider_row(name, providers[name], name in session_only))
            for name in sorted(providers)]
    app.push_screen(ProviderPickerScreen(rows),
                    lambda chosen: _provider_chosen(app, chosen))


def _provider_chosen(app: "VenastineApp", chosen) -> None:
    import credentials

    if chosen is None:
        app._transcript.write_system("No provider changed.")
        return
    if chosen is NEW_PROVIDER:
        app.push_screen(
            ProviderFormScreen(validate=_validate_new_provider),
            lambda answer: _provider_answered(app, None, answer))
        return
    if chosen in credentials.session_provider_names():
        # PE6: a session-only entry is a key held in memory (HD5); editing
        # it here would write it.
        app._transcript.write_error(
            f"{chosen} is connected for this session only and is not saved "
            f"anywhere, so there is nothing to edit; /disconnect {chosen.lower()} "
            f"removes it.")
        return
    entry = credentials.load_provider_data().get(chosen)
    if entry is None:
        app._transcript.write_error(f"{chosen} is no longer configured.")
        return
    native = chosen in model_connect.NATIVE_PROVIDERS
    v1 = bool(entry.get("is_v1_compatible")) and not native
    app.push_screen(
        ProviderFormScreen(chosen, entry, asks_url=v1, echoes=v1,
                           validate=_validate_provider_edit),
        lambda answer: _provider_answered(app, chosen, answer))


def _validate_new_provider(answer: dict):
    """The form's refusal for a new provider, or None (PE7): core/connect's
    name and URL rules, and a name that is not already configured."""
    import credentials

    if not answer.get("name"):
        return "A new provider needs a name."
    if not answer.get("url"):
        return "A new provider needs its base URL."
    try:
        preset = model_connect.custom_preset(answer["name"], answer["url"])
    except model_connect.ConnectError as exc:
        return str(exc)
    if preset.provider in credentials.load_provider_data():
        return (f"{preset.provider} is already configured; choose it from "
                f"the list to edit it.")
    return _key_refusal(answer)


def _validate_provider_edit(answer: dict):
    """An edited entry's refusal, or None (PE7): its URL by the rule it was
    added under, when the form asked for one, and the key's."""
    if answer.get("url") is not None:
        if not answer["url"]:
            return "The base URL cannot be empty."
        try:
            model_connect.check_endpoint_url(answer["url"])
        except model_connect.ConnectError as exc:
            return str(exc)
    return _key_refusal(answer)


def _key_refusal(answer: dict):
    """`clean_key`'s refusal of a typed key, /connect's rule, while the form
    is still open to fix it in. None and "" are keep and remove, not keys."""
    if not answer.get("key"):
        return None
    try:
        model_connect.clean_key(answer["key"])
    except model_connect.ConnectError as exc:
        return str(exc)
    return None


def _provider_answered(app: "VenastineApp", name, answer) -> None:
    import credentials
    import provider_store
    from core.client import forget_client

    say = app._transcript.write_system
    err = app._transcript.write_error
    if answer is None:
        say("No provider changed.")
        return
    if answer["action"] == "delete":
        _confirm_provider_delete(app, name)
        return
    existing = credentials.load_provider_data().get(name or "", {})
    if name is None:
        name = model_connect.custom_preset(answer["name"],
                                           answer["url"]).provider
        fields = {"API_URL": answer["url"].strip(), "is_v1_compatible": True}
    else:
        fields = {k: v for k, v in existing.items()
                  if k not in provider_store.NOT_FIELDS}
        if answer["url"] is not None:
            fields["API_URL"] = answer["url"].strip()
    fields.update(answer["flags"])
    # Validated while the form was open (`_key_refusal`), so this only
    # trims what a paste brings with it.
    key = answer["key"]
    if key:
        key = model_connect.clean_key(key)
    try:
        credentials.update_provider(name, fields, key=key)
    except (OSError, ValueError, provider_store.StoreError) as exc:
        err(f"Could not save {name}: {exc}")
        return
    forget_client(name)
    say(f"Saved {name} in {credentials.location()}: "
        f"{_provider_changes(existing, fields, key)}. The next request uses "
        f"it.")
    app.refresh_status()


def _provider_changes(before: dict, after: dict, key) -> str:
    """What a save changed, in words -- never a key's value."""
    changed = []
    if not before:
        changed.append(f"added at {after.get('API_URL')}")
    elif before.get("API_URL") != after.get("API_URL"):
        changed.append(f"URL now {after.get('API_URL')}")
    if key == "":
        changed.append("key removed")
    elif key:
        changed.append("key set" if not before else "key replaced")
    for flag, _words in PROVIDER_FLAGS:
        if flag in after and bool(before.get(flag)) != bool(after[flag]):
            changed.append(f"{flag} {'on' if after[flag] else 'off'}")
    return ", ".join(changed) or "nothing changed"


def _confirm_provider_delete(app: "VenastineApp", name: str) -> None:
    """PE4: asked, and refused for the provider this session is using."""
    import credentials
    from core.client import forget_client

    if name == app.provider_name:
        app._transcript.write_error(
            f"{name} is this session's provider. Switch with /model first, "
            f"then delete it.")
        return
    note = (" The ChatGPT sign-in stays: /disconnect chatgpt signs out."
            if name == "CHATGPT" else "")

    def confirmed(yes) -> None:
        if not yes:
            app._transcript.write_system(f"{name} is kept.")
            return
        if not credentials.delete_provider(name):
            app._transcript.write_error(f"{name} was not configured.")
            return
        forget_client(name)
        app._transcript.write_system(
            f"Deleted {name} from {credentials.location()}.{note}")
        app.refresh_status()

    app.push_screen(ConfirmScreen(
        f"Delete {name}?",
        f"This removes {name}'s entry from {credentials.location()}: its "
        f"URL, its flags and its key. The key itself still works anywhere "
        f"else it was copied.{note}", confirm_label="Delete"), confirmed)


# ---------------------------------------------------------------------------
# /ssh (ROADMAP_v3 §149)
# ---------------------------------------------------------------------------

_SSH_USAGE = "Usage: /ssh  or  /ssh use NAME"


def _ssh_target_label() -> str:
    """The sidebar line's words, or "" while the SSH backend is off (ST24):
    `sandbox.ssh_target_status`'s short half, the launch line's source."""
    from security.sandbox import ssh_target_status

    label, _detail = ssh_target_status()
    return label


def _ssh_rows(argument: str) -> list:
    """The panel's offers after `/ssh `: `use NAME` for each saved target.
    Nothing in a shared demo, which refuses the command."""
    if hosted.is_shared():
        return []
    typed = argument.lstrip()
    rows = []
    for target in ssh_targets.load().targets:
        offer = f"use {target.name}"
        if offer.startswith(typed):
            rows.append(SlashCommand(f"ssh {offer}", target.address, _cmd_ssh))
    return rows


def _cmd_ssh(app: "VenastineApp", args: str) -> None:
    """Add, edit, delete and switch SSH targets in the TUI (ROADMAP_v3 §149,
    ST1, ST8).

    `/ssh` opens a picker of saved targets and "+ New target"; a target
    opens one form holding its address, settings and secrets (ST3, ST4).
    `/ssh use NAME` makes a target the active one, which the next SSH
    command goes to. Every write lands in `ssh_targets.json`, and the
    secrets in the encrypted store under the master passphrase, asked for
    only when a save or a delete has a secret to touch (ST19, ST20).

    NOT MODEL-REACHABLE, `/secrets`' property: a slash command is typed by a
    person. Refused in a shared demo, for `/secrets`' reason (HD4, HD12), and
    while a turn runs (ST25), so a turn's later commands never go to a
    machine it did not start on. A background session already open keeps
    its connection (ST8), so a live one does not refuse it.

    CALLBACKS, NOT BLOCKING ASKS: a command handler runs on the UI thread,
    `_cmd_secrets`' reason.
    """
    err = app._transcript.write_error
    parts = args.split()
    if parts and not (len(parts) == 2 and parts[0].lower() == "use"):
        err(_SSH_USAGE)
        return
    if hosted.is_shared():
        err("/ssh is off in this shared demo: the shell tools it sets up are "
            "off here, and a shared server is no place to type a password. "
            "It works in a local install and in a private single-user "
            "deployment.")
        return
    if app.refuse_if_occupied("edit SSH targets", by_sessions=False):
        return
    if parts:
        _ssh_use(app, parts[1])
        return
    store = ssh_targets.load()
    if store.unreadable:
        err(f"The SSH targets file {store.path} cannot be read: "
            f"{store.unreadable}. Fix it or move it aside: /ssh never writes "
            f"over it, because that would lose the targets saved in it.")
        return
    rows = [(name, ssh_targets.row(store, name)) for name in store.names]
    app.push_screen(SshPickerScreen(rows),
                    lambda chosen: _ssh_chosen(app, chosen))


def _ssh_fields(target) -> dict:
    """A saved target as the form's fields."""
    return {"name": target.name, "host": target.host, "user": target.user,
            "port": str(target.port), "identity_file": target.identity_file,
            "remote_workspace": target.remote_workspace,
            "host_key": target.host_key}


def _ssh_open_form(app: "VenastineApp", name, fields: dict, stored,
                   error: str = "") -> None:
    """Push the form for *name* (None for a new target), and continue in
    `_ssh_answered` when it closes. "Save and use" is offered unless the
    target is already where commands go AND the remembered one, when it
    would change nothing (ST37)."""
    store = ssh_targets.load()
    active = (name is not None and store.active == name
              and ssh_targets.active_name() == name)
    app.push_screen(
        SshFormScreen(name, fields, stored=stored, active=active,
                      validate=lambda answer: ssh_targets.form_refusal(
                          answer, name, stored),
                      error=error),
        lambda answer: _ssh_answered(app, name, answer, stored))


def _ssh_chosen(app: "VenastineApp", chosen) -> None:
    if chosen is None:
        app._transcript.write_system("No SSH target changed.")
        return
    if chosen is NEW_SSH_TARGET:
        _ssh_open_form(app, None, {"port": str(ssh_targets.DEFAULT_PORT)},
                       (False, False, False))
        return
    store = ssh_targets.load()
    if chosen in store.problems:
        app._transcript.write_error(
            f"The SSH target `{chosen}` in {store.path} cannot be read: "
            f"{store.problems[chosen]}. Fix it in the file, or remove it "
            f"there.")
        return
    target = store.get(chosen)
    if target is None:
        app._transcript.write_error(f"The SSH target `{chosen}` is no longer "
                                    f"saved.")
        return
    _ssh_open_form(app, chosen, _ssh_fields(target), target.stored)


def _ssh_with_store(app: "VenastineApp", why: str, create: bool, then,
                    refused) -> None:
    """Call `then()` with the secrets store open, asking for the master
    passphrase -- or a new one when *create* and there is no store -- or
    `refused(sentence)` when it stays shut (ST19, ST20)."""
    from security import secrets

    if secrets.is_unlocked():
        then()
        return
    if not secrets.exists():
        if not create:
            then()
            return

        def created(first) -> None:
            if not first:
                refused("No master passphrase was chosen, so no secrets "
                        "store was made.")
                return
            try:
                secrets.create(first)
            except secrets.SecretsError as exc:
                refused(f"The secrets store could not be made: {exc}.")
                return
            then()

        app.push_screen(SecretScreen(
            "Choose a master passphrase",
            f"{why} It encrypts the secrets store at {secrets.store_path()}. "
            f"There is no recovery: if you forget it, delete the file and "
            f"start again.", confirm_label="Create"), created)
        return

    def opened(answer) -> None:
        if not answer:
            refused("The secrets store stayed locked.")
            return
        try:
            secrets.unlock(answer)
        except secrets.WrongPassphrase:
            refused("That passphrase did not open the secrets store.")
            return
        except secrets.SecretsError as exc:
            refused(f"The secrets store could not be opened: {exc}.")
            return
        then()

    app.push_screen(SecretScreen(
        "Unlock the secrets store",
        f"{why} Stored at {secrets.store_path()}."), opened)


def _ssh_answered(app: "VenastineApp", old, answer, stored) -> None:
    """The form closed. What a save means is `ssh_targets.save_form`'s,
    which the CLI's `--ssh` calls too (ST10); asking for the passphrase
    first, in a modal, is this shell's."""
    say = app._transcript.write_system
    err = app._transcript.write_error
    if answer is None:
        say("No SSH target changed.")
        return
    if answer["action"] == "delete":
        _confirm_ssh_delete(app, old)
        return
    target, _problem = ssh_targets.form_target(answer)  # validated while open
    new = target.name
    store = ssh_targets.load()
    if store.unreadable:
        err(f"The SSH target `{new}` was not saved: {store.path} cannot be "
            f"read: {store.unreadable}.")
        return
    values, copies, remove = ssh_targets.secret_plan(answer, old, new, stored)
    needs_store = bool(values or copies or remove)
    reopen_fields = {key: answer[key] for key in (
        "name", "host", "user", "port", "identity_file", "remote_workspace",
        "host_key")}

    def write() -> None:
        try:
            saved = ssh_targets.save_form(answer, old, stored)
        except ssh_targets.FormRefused as exc:
            refused(str(exc))
            return
        except ssh_targets.TargetsError as exc:
            err(str(exc))
            return
        words = ssh_targets.saved_words(old, saved, answer,
                                        when="the next one")
        say(words + (_ssh_backend_off() if answer.get("use") else ""))
        app.refresh_ssh_line()

    def refused(why: str) -> None:
        # ST19: nothing is saved, and the form comes back with what was
        # typed apart from the secrets.
        _ssh_open_form(app, old, reopen_fields, stored,
                       error=f"{why} Nothing was saved: type the secrets "
                             f"again and save.")

    if not needs_store:
        write()
        return
    _ssh_with_store(
        app, f"Saving the SSH target `{new}` writes its secrets there.",
        create=bool(values), then=write, refused=refused)


def _ssh_backend_off() -> str:
    """The clause for a target picked while the backend is off."""
    if posture.current().allow_ssh_backend:
        return ""
    return (" The SSH backend is off: ssh_commands: ask in config.yaml or "
            "/config turns it on, from the next launch.")


def _ssh_use(app: "VenastineApp", name: str) -> None:
    """`/ssh use NAME` (ST8): the next SSH command goes to *name*, and it
    is remembered. A pick `--ssh-target` made for this launch ends: the
    newer choice wins (ST37)."""
    store = ssh_targets.load()
    picked = ssh_targets.launch_pick()
    if store.active == name and store.get(name) is not None \
            and picked in (None, name):
        app._transcript.write_system(f"`{name}` is already the active SSH "
                                     f"target.")
        return
    try:
        ssh_targets.use(name)
    except ssh_targets.TargetsError as exc:
        app._transcript.write_error(str(exc))
        return
    target = ssh_targets.load().get(name)
    ended = ""
    if picked is not None and picked != name:
        ended = (f" It replaces `{picked}`, which --ssh-target picked for "
                 f"this launch, and is remembered for the next.")
    elif picked == name:
        ended = " It is remembered for the next launch too."
    app._transcript.write_system(
        f"SSH commands now go to `{name}` ({target.address}), from the next "
        f"one.{ended}{_ssh_backend_off()}")
    app.refresh_ssh_line()


def _confirm_ssh_delete(app: "VenastineApp", name: str) -> None:
    """Asked; the target's secrets go with it (ST20), so the master
    passphrase is asked for when the store may hold one and is locked, and
    a refusal deletes nothing. The active target may be deleted, and the
    question says what that leaves (ST21, ST39). The words and the write
    are `ssh_targets`', which the CLI's `--ssh delete` uses too."""
    from security import secrets

    body, may_hold = ssh_targets.delete_question(name)
    active = ssh_targets.active_name() == name

    def go() -> None:
        try:
            removed = ssh_targets.delete_with_secrets(name)
        except ssh_targets.TargetsError as exc:
            app._transcript.write_error(str(exc))
            return
        app._transcript.write_system(
            ssh_targets.deleted_words(name, removed, active))
        app.refresh_ssh_line()

    def confirmed(yes) -> None:
        if not yes:
            app._transcript.write_system(f"`{name}` is kept.")
            return
        if may_hold and secrets.exists() and not secrets.is_unlocked():
            _ssh_with_store(
                app, f"Deleting `{name}` deletes its secrets too.",
                create=False, then=go,
                refused=lambda why: app._transcript.write_error(
                    f"`{name}` was not deleted: {why}"))
            return
        go()

    app.push_screen(ConfirmScreen(f"Delete the SSH target {name}?", body,
                                  confirm_label="Delete"), confirmed)


def _cmd_mentions(app: VenastineApp, args: str) -> None:
    if args and args not in ("ignored on", "ignored off"):
        app._transcript.write_error("Usage: /mentions [ignored on|off]")
        return
    index = app._mention_index
    if args:
        index.show_ignored = args == "ignored on"
    _, label = index.matching("")
    app._transcript.write_system(
        f"@ files: {label}. Project: {index.root or 'not initialized'}. "
        "User-created files appear after restart; files created by write refresh automatically.")


def register_builtin_commands() -> None:
    """Idempotent — registering by name overwrites, so a re-import or a
    second app instance in the test suite does not duplicate entries.

    Names, summaries, usage and aliases are core/commands.py's catalog's
    since ROADMAP_v3 §89 (#8): this binds handlers to them, and the CLI
    binds its own to the same entries."""
    for command in (
        bind("help", _cmd_help),
        bind("mentions", _cmd_mentions),
        bind("theme", _cmd_theme),
        bind("effort", _cmd_effort),
        bind("thinking", _cmd_thinking),
        bind("model", _cmd_model),
        bind("connect", _cmd_connect, complete=_connect_rows),
        bind("disconnect", _cmd_disconnect, complete=_disconnect_rows),
        bind("providers", _cmd_providers),
        bind("critic", _cmd_critic),
        bind("embedder", _cmd_embedder),
        bind("submodel", _cmd_submodel),
        bind("fallback", _cmd_fallback),
        bind("research", _cmd_research),
        bind("compact", _cmd_compact),
        bind("window", _cmd_window),
        bind("trigger", _cmd_trigger),
        bind("network", _cmd_network),
        bind("doctor", _cmd_doctor),
        bind("usage", _cmd_usage),
        bind("classifier", _cmd_classifier),
        bind("plugin", _cmd_plugin, complete=_plugin_rows),
        bind("config", _cmd_config, complete=_config_rows),
        bind("setup", _cmd_setup),
        bind("secrets", _cmd_secrets),
        bind("ssh", _cmd_ssh, complete=_ssh_rows),
        bind("claims", _cmd_claims),
        bind("copy", _cmd_copy),
        bind("threads", _cmd_threads),
        bind("resume", _cmd_resume),
        bind("new", _cmd_new),
        bind("kill", _cmd_kill),
        bind("quit", _cmd_quit),
    ):
        commands.register(command)


register_builtin_commands()
register_agent_commands()  # §18: /agent, /goal, /grill-me
register_skill_commands()  # §19: /skill
register_memory_commands()  # §21b: /memories, /forget
register_init_commands()  # §24: /init


def run(provider_name: str, model: str, settings: dict | None = None,
        cli_pinned: bool = False, startup_notices: "list[str] | None" = None,
        effort: str | None = None, effort_pinned: bool = False,
        thread_id: UUID | None = None, refs: "list[str] | None" = None,
        provider_origin: str | None = None, model_origin: str | None = None,
        effort_origin: str | None = None, setup: str | None = None):
    """Entry point used by main.py --tui.

    `cli_pinned` says whether --provider/--model named this launch's
    pair (§43, RM3). main.resolve_runtime_defaults has already collapsed
    the flags into `provider_name`/`model` by here, so the app cannot
    tell by looking -- and a flag has to outrank a remembered choice.

    ROADMAP_v3 §101: the rest of what a command line can ask a TUI launch
    for. `effort` is main.resolve_effort's answer, read only when
    `effort_pinned` says --effort named it (LF1), for cli_pinned's reason;
    `thread_id` is --thread, opened at mount (LF2); `refs` is --ref,
    attached at mount through the writer /ref uses. Every other flag is
    either refused before this is called or exits instead of a shell, and
    `TestEveryFlagReachesTheTuiOrIsRefused` in tests/test_cli.py holds
    that census (LF3).

    `startup_notices` is batch 121: pre-mount lines main() could not
    print, because this screen erases stdout the moment it renders and
    the log handler that would have carried them attaches at mount. on
    _mount writes each into the transcript.

    RETURNS whatever the app exited with, which is `None` for every exit
    except a `/config` write the user chose to apply (batch 84): that one
    returns a `config_edit.RestartRequest`, and `main.py` relaunches on it
    after its own teardown has run.
    """
    config_loader_settings = settings if settings is not None else config_loader.get_settings()
    return VenastineApp(provider_name, model, config_loader_settings,
                        cli_pinned=cli_pinned,
                        startup_notices=startup_notices,
                        effort=effort, effort_pinned=effort_pinned,
                        launch_thread=thread_id,
                        launch_refs=refs,
                        provider_origin=provider_origin,
                        model_origin=model_origin,
                        effort_origin=effort_origin,
                        launch_setup=setup).run()
