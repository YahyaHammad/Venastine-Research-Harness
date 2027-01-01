"""
test_tui.py

ROADMAP_v2 §16 acceptance criteria, driven through Textual's own pilot
(`App.run_test()`) rather than by calling handlers directly -- a handler
called by hand proves the function works, not that the app wires it up.

The two criteria that matter are AC2 and AC3, and both are about things
that look fine until they aren't:

  AC2  a permission prompt mid-loop must resume the SAME generator with the
       user's answer. Asserted against the DISPATCHED TOOL, not against the
       modal appearing -- a modal that renders and then drops the answer on
       the floor leaves the worker thread blocked forever on
       the response channel's queue, which looks like a hang, not a bug.

  AC3  a tool call that raises must not kill the app. Textual's run_worker
       defaults to exit_on_error=True, so the natural implementation tears
       the whole TUI down on a transient network error.

These use @pytest.mark.asyncio explicitly rather than switching pytest.ini
to asyncio_mode=auto: ARCHITECTURE §4.13 records "no asyncio" as a property
of pytest.ini, and per-test markers keep that true.
"""

import asyncio
import json
import logging
import queue
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from rich.cells import cell_len

import config
import config_edit
import ssh_targets
from core import setup
from core.events import LoopEvent
from tests.conftest import (
    make_model_response,
    make_stream_sequence,
    pump,
    settle,
    whole_line_style,
)
from tui.app import (
    EffortLevelsReady,
    LoopEventMessage,
    VenastineApp,
    _cmd_config,
    _config_pending_lines,
    _config_rows,
)
from tui.commands import registry as commands
from tui.screens import (
    ConfirmScreen,
    PermissionScreen,
    QuestionScreen,
    ScrollBox,
)
from tui.widgets import (
    SUGGEST_HIGHLIGHT,
    SUGGEST_HINT_MOVE,
    SUGGEST_HINT_REST,
    SUGGEST_HINT_SEP,
    SUGGEST_MAX_ENTRIES,
    SUGGEST_MAX_LINES,
    SUGGEST_MAX_ROWS,
    PromptInput,
    SlashSuggest,
)


class TestTheGrantPickerAndAttendedResearch:
    """The research surfaces that gate a run: the grant picker that
    authorises it, and the attended flag that lets the model ask.
    """

    @pytest.mark.asyncio
    async def test_research_grant_picker_authorises_the_run(self, mocker):
        """§25 R1 end to end in the TUI: /research --grant opens the picker,
        and what the user ticks becomes the RunAuthorization the pipeline
        receives.

        Asserted on the pipeline's authorization argument, not on the modal
        rendering -- the same reasoning as AC2. A picker that appears and then
        drops the answer would look correct on screen and grant nothing.
        """
        from tui.app import _cmd_research
        from tui.screens import GrantPickerScreen

        mocker.patch("core.reasoning.authorization.candidates",
                     return_value=[("mcp__lib__search", "Search."),
                                   ("mcp__lib__write", "Write.")])
        captured = {}
        mocker.patch(
            "core.reasoning.orchestrator.stream_deep_research_pipeline",
            side_effect=lambda **kw: (captured.update(kw), _stub_events())[1])

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            _cmd_research(app, "--grant what is entropy")
            assert await settle(
                pilot, lambda: isinstance(app.screen, GrantPickerScreen)), \
                "the picker never opened"

            app.screen.dismiss({"mcp__lib__search"})
            assert await settle(pilot, lambda: "authorization" in captured), \
                "the pipeline never started after the picker was answered"

        auth = captured["authorization"]
        assert auth is not None
        assert auth.granted_tools == {"mcp__lib__search"}
        # The one the user did NOT tick stays gated -- per-tool, not per-set.
        assert "mcp__lib__write" not in auth.granted_tools
        assert captured["user_query"] == "what is entropy"


    @pytest.mark.asyncio
    async def test_research_attended_flag_gives_the_pipeline_a_provider(self, mocker):
        """§25 R9/R10 in the TUI: /research --attended reaches the pipeline as
        a RunAuthorization carrying a provider, so gated tools stop being
        hidden and each call raises the modal instead.

        Asserted on the bundle the pipeline receives. Testing the flag splitter
        alone would pass against a shell that parses --attended perfectly and
        then never builds anything from it.
        """
        from tui.app import _cmd_research

        mocker.patch("core.reasoning.authorization.candidates", return_value=[])
        captured = {}
        mocker.patch(
            "core.reasoning.orchestrator.stream_deep_research_pipeline",
            side_effect=lambda **kw: (captured.update(kw), _stub_events())[1])

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            _cmd_research(app, "--attended what is entropy")
            assert await settle(pilot, lambda: "authorization" in captured)

        auth = captured["authorization"]
        assert auth is not None, "--attended produced no authorization"
        assert auth.provider is not None
        assert auth.provider.honour_run_scope is False   # R11
        assert auth.granted_tools == set()               # attended, nothing granted
        assert captured["user_query"] == "what is entropy"


    @pytest.mark.asyncio
    async def test_attended_survives_grant_when_nothing_can_be_granted(self, mocker):
        """#106. §25 made authorization TWO independent axes -- a grant set,
        possibly empty, and an ApprovalProvider, possibly absent. This branch
        collapsed them: `_start_research(app, query, None)` dropped the
        provider along with the grant, and §25 documents None as the pre-§25
        status quo, "no grants, nobody to ask, every gated tool hidden from
        every pass". So adding --grant to an --attended run turned attended
        OFF, and the run proceeded looking supervised.

        The twin of test_research_attended_flag_gives_the_pipeline_a_provider
        above, with the same fixture, differing only by the flag. Asserted on
        the bundle the PIPELINE receives, because the failure is silent
        everywhere else -- nothing errors, the run just quietly stops being
        attended.

        R13 is why this is not a corner case any more. With every built-in
        either ungated, param-dependent or excluded by policy, candidates()
        is empty until an MCP server connects -- so `candidates` patched to
        [] here is the DEFAULT install, not a contrived one."""
        from tui.app import _cmd_research

        mocker.patch("core.reasoning.authorization.candidates", return_value=[])
        captured = {}
        mocker.patch(
            "core.reasoning.orchestrator.stream_deep_research_pipeline",
            side_effect=lambda **kw: (captured.update(kw), _stub_events())[1])

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            _cmd_research(app, "--attended --grant what is entropy")
            assert await settle(pilot, lambda: "authorization" in captured)

        auth = captured["authorization"]
        assert auth is not None, "--grant discarded the attended provider"
        assert auth.provider is not None
        assert auth.provider.honour_run_scope is False   # R11 still holds
        assert auth.granted_tools == set()               # nothing WAS grantable
        assert captured["user_query"] == "what is entropy"


    @pytest.mark.asyncio
    async def test_grant_alone_with_nothing_grantable_still_authorises_nothing(self,
            mocker):
        """The other side of #106's fix, so it cannot overshoot.

        `_authorization_for` returns None when attended is off, and that must
        survive: a bare --grant with nothing to grant is genuinely the
        pre-§25 status quo, and manufacturing a bundle there would hand the
        pipeline a provider nobody asked for."""
        from tui.app import _cmd_research

        mocker.patch("core.reasoning.authorization.candidates", return_value=[])
        captured = {}
        mocker.patch(
            "core.reasoning.orchestrator.stream_deep_research_pipeline",
            side_effect=lambda **kw: (captured.update(kw), _stub_events())[1])

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            _cmd_research(app, "--grant what is entropy")
            assert await settle(pilot, lambda: "authorization" in captured)

        assert captured["authorization"] is None


    @pytest.mark.asyncio
    async def test_research_attended_can_be_persisted_in_settings(self, mocker):
        """R12's asymmetry from the TUI side: the MODE comes out of
        settings.json, and a persisted mode can only ever ADD prompts."""
        from tui.app import _cmd_research

        mocker.patch("core.reasoning.authorization.candidates", return_value=[])
        captured = {}
        mocker.patch(
            "core.reasoning.orchestrator.stream_deep_research_pipeline",
            side_effect=lambda **kw: (captured.update(kw), _stub_events())[1])

        app = VenastineApp("ANTHROPIC", "test-model",
                           {"research": {"approval_mode": "attended"}})
        async with app.run_test() as pilot:
            _cmd_research(app, "what is entropy")     # no flag
            assert await settle(pilot, lambda: "authorization" in captured)

        assert captured["authorization"] is not None
        assert captured["authorization"].provider is not None


    @pytest.mark.asyncio
    async def test_cancelling_the_grant_picker_cancels_the_run(self, mocker):
        """Dismissing with None means "I did not mean to start this", which is
        a different answer from ticking nothing. Running anyway would start a
        ten-pass job the user just tried to back out of."""
        from tui.app import _cmd_research
        from tui.screens import GrantPickerScreen

        mocker.patch("core.reasoning.authorization.candidates",
                     return_value=[("mcp__lib__search", "Search.")])
        started = []
        mocker.patch("core.reasoning.orchestrator.stream_deep_research_pipeline",
                     side_effect=lambda **kw: (started.append(kw), _stub_events())[1])

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            _cmd_research(app, "--grant what is entropy")
            assert await settle(
                pilot, lambda: isinstance(app.screen, GrantPickerScreen))
            app.screen.dismiss(None)
            await pump(pilot, 20)
            assert started == [], "cancelling the picker still started the run"
            assert app._busy is False


    @pytest.mark.asyncio
    async def test_attended_research_shows_the_modal_and_returns_the_answer(self):
        """§25 R9 in the TUI: a research pass asking mid-run gets the same
        PermissionScreen the chat path uses, and the worker's blocking call
        returns what the user clicked.

        Driven through ask_permission_blocking directly on a worker thread,
        because that is the exact call the response channel makes (§23) --
        going via a whole pipeline run would test the orchestrator instead.
        """
        import threading

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            answer = {}

            def worker():
                answer["value"] = app.ask_permission_blocking(
                    "mcp__a__gated", {"q": "x"}, "notice text")

            t = threading.Thread(target=worker, daemon=True)
            t.start()

            assert await settle(
                pilot, lambda: isinstance(app.screen, PermissionScreen)), \
                "the research approval modal never opened"
            app.screen.dismiss(True)

            assert await settle(pilot, lambda: "value" in answer), \
                "the worker never unblocked"
            assert answer["value"] is True


    @pytest.mark.asyncio
    async def test_quitting_during_an_attended_research_prompt_releases_the_worker(self):
        """The f10 invariant, fourth instance. Textual runs thread workers on
        NON-daemon executor threads and cannot interrupt one blocked in
        Queue.get(), so an exit that does not answer the channel leaves
        App.run() unable to return -- a hang, not an error.

        ask_permission_blocking reuses `_permission_channel` precisely so the
        existing release path covers it; a private queue would have been a
        fourth uncovered dismissal route.

        Asserted on the REGISTRATION first, because that assertion NAMES the
        cause -- the research prompt's channel being the one the release path
        knows about. Same instinct as the chat-side f10 test, which asserts
        channel.puts == [False].

        CORRECTION (TECHNICAL_DEBT 8, 2026-08-07), on two counts.

        This docstring used to add "Textual dismisses open screens during
        shutdown, which fires the modal's own callback and answers the queue
        anyway". That is **false** on textual 1.0.0: `_result_callbacks` is
        invoked only from `Screen.dismiss()` (`screen.py:1442`), and
        `App._close_all()` prunes screens without going near it.
        `_release_permission_channel` is the only thing that unblocks this
        worker.

        It then concluded that "a liveness assertion here proves nothing".
        Also false, and measured: neuter `_release_permission_channel` so it
        puts nothing, and the `not t.is_alive()` assertion below is the one
        that fails. The reason is a second no-timeout block, not the queue --
        the worker times out of `channel.get`, then calls
        `call_from_thread(on_timeout, screen)`, whose `future.result()` has no
        timeout and whose event loop `exit()` has already stopped. So it parks
        there instead, and stays alive.

        Both assertions therefore earn their place: liveness catches the
        regression, the registration says which regression it was.
        """
        import threading

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            answer = {}

            def worker():
                answer["value"] = app.ask_permission_blocking(
                    "mcp__a__gated", {}, None)

            t = threading.Thread(target=worker, daemon=True)
            t.start()
            assert await settle(
                pilot, lambda: isinstance(app.screen, PermissionScreen))

            # THE assertion: the research prompt's channel is the one the
            # existing release path knows about. A private queue here would
            # leave a worker parked on a Queue.get() nothing can answer.
            assert app._permission_channel is not None, \
                "the research approval channel is invisible to _release_permission_channel"

            app.exit()

            t.join(timeout=10)
            assert not t.is_alive(), "exit() left the worker blocked on approval"
            assert answer["value"] is False, "an unanswered exit must deny"


def _stub_run():
    from core.reasoning.base import PipelineRun
    run = PipelineRun(user_query="q")
    run.final_report = "report"
    return run


def _stub_events(run=None, extra=()):
    """A canned PipelineEvent stream, ending in run_complete.

    §22 repointed both shells from run_deep_research_pipeline (which
    drains) to stream_deep_research_pipeline (which yields), so a double
    patched at the old name silently stops intercepting and the REAL
    pipeline runs. Every research double in this file goes through here
    so that cannot happen quietly.
    """
    from core.reasoning.events import PipelineEvent
    return iter(list(extra) + [
        PipelineEvent(kind="run_complete", run=run or _stub_run()),
    ])


@pytest.fixture
def _mocked_loop(mocker):
    """A loop whose model call is canned: one tool call, then plain text.

    The example tool is web_search rather than shell because shell is
    globally permission-disabled by default -- and since the loop now
    checks reachability BEFORE prompting (review f55), a globally denied
    tool never reaches a modal at all. Demonstrating the permission
    round-trip on a tool the model can never actually call was proving
    the wrong thing.
    """
    mocker.patch("core.loop.api_initialization", return_value=object())
    with_tool = make_model_response(
        text="", tool_calls=[{"id": "t1", "name": "web_search", "input": {"query": "x"}}],
    )
    done = make_model_response(text="all done")
    mocker.patch(
        "core.loop.call_model_stream",
        side_effect=make_stream_sequence(with_tool, done),
    )
    return mocker


# ---------------------------------------------------------------------------
# ---- AC2: the permission round-trip ---------------------------------------
# ---------------------------------------------------------------------------


class TestThePermissionRoundTrip:
    """AC2. A permission prompt resumes the SAME generator it suspended."""

    @pytest.mark.asyncio
    async def test_ac2_approving_a_permission_prompt_resumes_the_same_generator(self, _mocked_loop):
        """Approve -> the tool actually runs.

        The assertion is on registry.dispatch, because that is the only thing
        that proves the generator was resumed rather than restarted: a fresh
        generator would re-issue the model call, and a dropped answer would
        never reach dispatch at all.
        """
        _mocked_loop.patch("core.loop.registry.approval_needed", return_value=True)
        dispatch = _mocked_loop.patch(
            "core.loop.registry.dispatch", return_value={"result": "ran"})

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "do a thing"
            await pilot.press("enter")

            assert await settle(
                pilot, lambda: isinstance(app.screen, PermissionScreen)
            ), "permission modal never appeared"

            await pilot.click("#allow")
            assert await settle(pilot, lambda: dispatch.called), "tool never dispatched"

        name, params = dispatch.call_args[0][0], dispatch.call_args[0][1]
        assert name == "web_search"
        assert params == {"query": "x"}


    @pytest.mark.asyncio
    async def test_ac2_denying_a_permission_prompt_blocks_the_tool(self, _mocked_loop):
        """Deny -> the tool does NOT run, and the loop still finishes.

        The second half matters as much as the first: a denial that left the
        worker blocked would be indistinguishable from a hang.
        """
        _mocked_loop.patch("core.loop.registry.approval_needed", return_value=True)
        dispatch = _mocked_loop.patch("core.loop.registry.dispatch")

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "do a thing"
            await pilot.press("enter")
            assert await settle(pilot, lambda: isinstance(app.screen, PermissionScreen))

            await pilot.click("#deny")
            assert await settle(pilot, lambda: app._busy is False), "turn never finished"

        dispatch.assert_not_called()


    @pytest.mark.asyncio
    async def test_ac2_escape_denies_rather_than_hanging(self, _mocked_loop):
        """Escape dismisses the modal. It must resolve to a denial, not to
        None -- the worker is blocked on a queue.get() that only a real value
        releases."""
        _mocked_loop.patch("core.loop.registry.approval_needed", return_value=True)
        dispatch = _mocked_loop.patch("core.loop.registry.dispatch")

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "do a thing"
            await pilot.press("enter")
            assert await settle(pilot, lambda: isinstance(app.screen, PermissionScreen))

            await pilot.press("escape")
            assert await settle(pilot, lambda: app._busy is False), "escape left the loop blocked"

        dispatch.assert_not_called()


# ---------------------------------------------------------------------------
# ---- a modal must not shadow the transcript out of existence --------------
# ---------------------------------------------------------------------------
#
# `app.query_one` searches the ACTIVE screen, so a pushed modal hid
# `#transcript` and `_transcript` raised NoMatches (§27). That was fine
# wherever a caller caught it and fatal everywhere else, because an
# exception out of a Textual message handler takes the app down -- and the
# handlers that cannot catch it are exactly the ones whose occasion IS an
# open modal. It reached CI as
# `test_ac2_denying_a_permission_prompt_blocks_the_tool` dying on NoMatches
# with no modal-related code anywhere near it: the trigger was a routed
# WARNING from an unrelated worker landing while the permission modal was up.
#
# Three entry points, measured separately below because they fail
# independently. Each one killed the app before the transcript was held.


async def _with_a_modal_up(pilot, app, act):
    """Run `act()` with a ConfirmScreen on top. Returns the entry texts.

    The transcript is taken BEFORE the modal opens, which is the spelling
    the suite already uses elsewhere for this reason -- reading it after
    is the thing under test, not the way to test it.
    """
    await pilot.pause()
    transcript = app._transcript
    app.push_screen(ConfirmScreen("Confirm", "body", "Yes"))
    assert await settle(pilot, lambda: isinstance(app.screen, ConfirmScreen)), \
        "the modal never opened, so nothing was shadowed"
    act()
    await pilot.pause()
    await pilot.pause()
    assert app.is_running, "the app died under the modal"
    return [text for _, text in transcript._entries]


class TestAModalMustNotShadowTheTranscript:
    """A modal is pushed OVER the transcript, not in place of it: what is
    written while one is open still has to arrive.
    """

    @pytest.mark.asyncio
    async def test_a_routed_warning_under_a_modal_reaches_the_transcript(self):
        """The CI failure, reduced. TranscriptLogHandler exists because the
        TUI detaches stderr, so a warning that is dropped instead of drawn is
        invisible everywhere but logs/app.log -- and one that arrives during
        an approval is exactly the kind worth seeing."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            texts = await _with_a_modal_up(
                pilot, app,
                lambda: logging.getLogger("tests.modal").warning("the disk is full"))

        assert any("disk is full" in t for t in texts), (
            f"the warning never reached the transcript; entries were {texts}")


    @pytest.mark.asyncio
    async def test_a_worker_report_under_a_modal_does_not_kill_the_app(self):
        """The effort-levels probe runs in a thread worker started at mount,
        so its report lands whenever it lands -- including mid-approval. It
        writes to the transcript on the failure path."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await _with_a_modal_up(
                pilot, app,
                lambda: app.post_message(EffortLevelsReady(
                    None, RuntimeError("probe failed"), "high", True)))


    @pytest.mark.asyncio
    async def test_a_timeout_narration_under_a_modal_reaches_the_transcript(self):
        """_timed_out_ask's whole occasion is an open modal, and its second
        branch -- the user answered microseconds late, so THAT screen is gone
        -- can still run with another one on top."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            already_gone = ConfirmScreen("Gone", "body", "Yes")
            texts = await _with_a_modal_up(
                pilot, app,
                lambda: app._timed_out_ask(
                    already_gone, dismiss_with=False,
                    on_timeout_line="[no answer]", after_line="[late answer]"))

        assert any("late answer" in t for t in texts), (
            f"the narration never reached the transcript; entries were {texts}")


    @pytest.mark.asyncio
    async def test_a_narration_that_raises_still_declines(self, mocker):
        """The masking half. _blocking_modal's contract is to return the raw
        dismissal value, and None is what decode turns into the declining
        default. A failure while merely SAYING the request timed out used to
        escape as an exception, get logged by interaction.ask as "response
        channel raised", and name itself as the cause of a refusal it did not
        cause -- hiding whatever actually broke.
        """
        mocker.patch.object(config, "ATTENDED_APPROVAL_TIMEOUT_S", 0.05)
        app = VenastineApp("ANTHROPIC", "test-model", {})

        def explode(screen):
            raise RuntimeError("the narration itself fell over")

        async with app.run_test() as pilot:
            await pilot.pause()
            answer = await asyncio.to_thread(
                app._blocking_modal,
                ConfirmScreen("Confirm", "body", "Yes"), on_timeout=explode)

        assert answer is None, (
            f"a broken narration changed the answer to {answer!r}; the request "
            "must still decline")


# ---------------------------------------------------------------------------
# ---- AC3: a raising tool must not kill the app ----------------------------
# ---------------------------------------------------------------------------


class TestARaisingToolMustNotKillTheApp:
    """AC3. A tool that raises is reported, and the shell survives it."""

    @pytest.mark.asyncio
    async def test_ac3_exception_in_a_tool_does_not_terminate_the_app(self, _mocked_loop):
        """A non-ToolCallDenied exception escapes _run() by design (core/events
        has no error variant -- see its docstring). The app must survive it and
        report it.
        """
        _mocked_loop.patch("core.loop.registry.approval_needed", return_value=False)
        _mocked_loop.patch(
            "core.loop.registry.dispatch",
            side_effect=RuntimeError("transient network failure"),
        )

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "do a thing"
            await pilot.press("enter")

            assert await settle(pilot, lambda: app._busy is False), "turn never finished"
            # The whole point: still alive after the worker raised.
            assert app.is_running
            assert app._raven.state.key == "idle", "raven must not be stuck mid-activity"


# ---------------------------------------------------------------------------
# ---- Shell behaviour ------------------------------------------------------
# ---------------------------------------------------------------------------


class TestTheShellsOwnBehaviour:
    """The lines the shell answers itself, without reaching the model."""

    @pytest.mark.asyncio
    async def test_unknown_slash_command_is_not_sent_to_the_model(self, mocker):
        """A mistyped command must say so, not silently become a chat turn that
        costs a request."""
        mocker.patch("core.loop.api_initialization", return_value=object())
        stream = mocker.patch("core.loop.call_model_stream")

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "/definitelynotacommand"
            await pilot.press("enter")
            await pilot.pause()
            assert app._busy is False

        stream.assert_not_called()


    @pytest.mark.asyncio
    async def test_theme_command_switches_and_rejects_unknown_names(self):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "/theme light-green"
            await pilot.press("enter")
            await pilot.pause()
            assert app.theme == "light-green"

            app.query_one("#prompt").value = "/theme chartreuse"
            await pilot.press("enter")
            await pilot.pause()
            assert app.theme == "light-green", "an unknown theme must not change the app"


    @pytest.mark.asyncio
    async def test_theme_preference_from_settings_is_applied_at_mount(self):
        app = VenastineApp("ANTHROPIC", "test-model", {"tui": {"theme": "dark-blue"}})
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app.theme == "dark-blue"


    @pytest.mark.asyncio
    async def test_unknown_theme_in_settings_falls_back_rather_than_crashing(self):
        """config_loader type-checks tui.theme as a string but cannot know the
        valid names; a stale one must not stop the app starting."""
        app = VenastineApp("ANTHROPIC", "test-model", {"tui": {"theme": "retired-theme"}})
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app.theme == "dark-plain"


# ---------------------------------------------------------------------------
# ---- The remembered theme -------------------------------------------------
# ---------------------------------------------------------------------------
#
# A theme chosen in one session is the theme the next one mounts on. The
# store is a user-tier file BESIDE settings.json (tui/preferences.py), not
# a write into it: settings.json is the one config file where a trusted
# project tier beats the user tier (D29), so a session rewriting it is a
# decision rather than a convenience. That rule is unchanged here.
#
# `isolate_ui_preferences` is autouse, so every test in this file already
# has its own disposable store; the ones below take it by name only when
# they want to look at the file.


class TestTheRememberedTheme:
    """/theme picks one, and the next launch starts on it."""

    @pytest.mark.asyncio
    async def test_theme_command_is_remembered_for_the_next_launch(self,
            isolate_ui_preferences):
        """The reported defect: /theme applied, and then the next launch came
        up on the default again."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "/theme ember"
            await pilot.press("enter")
            await pilot.pause()
            assert app.theme == "ember"

        stored = json.loads(isolate_ui_preferences.read_text(encoding="utf-8"))
        assert stored["theme"] == "ember"
        assert stored["settings_theme"] is None, \
            "settings.json named no theme, and that has to be recorded as a " \
            "fact rather than as the resolved default"

        nextrun = VenastineApp("ANTHROPIC", "test-model", {})
        async with nextrun.run_test() as pilot:
            await pilot.pause()
            assert nextrun.theme == "ember"


    @pytest.mark.asyncio
    async def test_a_theme_set_outside_the_slash_command_is_remembered(self):
        """ctrl+p's command palette sets App.theme directly, and offers
        Textual's own built-ins beside this project's fourteen. Hooking
        _cmd_theme alone would have made that route a silent no-op, so the
        hook is watch_theme -- and the restore then has to accept a name
        themes.resolve() has never heard of."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            app.theme = "nord"
            await pilot.pause()

        nextrun = VenastineApp("ANTHROPIC", "test-model", {})
        async with nextrun.run_test() as pilot:
            await pilot.pause()
            assert nextrun.theme == "nord"


    @pytest.mark.asyncio
    async def test_an_edited_tui_theme_outranks_a_remembered_choice(self):
        """The staleness rule. A remembered theme wins only while tui.theme
        still says what it said when the choice was made -- otherwise editing
        settings.json would be a permanent silent no-op for anyone who had
        ever typed /theme."""
        first = VenastineApp("ANTHROPIC", "test-model",
                             {"tui": {"theme": "dark-blue"}})
        async with first.run_test() as pilot:
            first.query_one("#prompt").value = "/theme matrix"
            await pilot.press("enter")
            await pilot.pause()
            assert first.theme == "matrix"

        edited = VenastineApp("ANTHROPIC", "test-model",
                              {"tui": {"theme": "dark-green"}})
        async with edited.run_test() as pilot:
            await pilot.pause()
            assert edited.theme == "dark-green", \
                "tui.theme changed since the choice was recorded, so the file " \
                "re-asserts itself"

        unchanged = VenastineApp("ANTHROPIC", "test-model",
                                 {"tui": {"theme": "dark-blue"}})
        async with unchanged.run_test() as pilot:
            await pilot.pause()
            assert unchanged.theme == "matrix", \
                "tui.theme is what it was, so the live choice still stands"


    @pytest.mark.asyncio
    async def test_adding_tui_theme_to_settings_re_asserts_it(self):
        """None and "dark-plain" must not compare equal. The staleness key is
        the RAW settings value, so ADDING tui.theme -- not only changing an
        existing one -- outranks an older /theme."""
        first = VenastineApp("ANTHROPIC", "test-model", {})
        async with first.run_test() as pilot:
            first.query_one("#prompt").value = "/theme matrix"
            await pilot.press("enter")
            await pilot.pause()

        added = VenastineApp("ANTHROPIC", "test-model",
                             {"tui": {"theme": "dark-plain"}})
        async with added.run_test() as pilot:
            await pilot.pause()
            assert added.theme == "dark-plain"


    @pytest.mark.asyncio
    async def test_a_remembered_theme_that_no_longer_exists_falls_back(self,
            isolate_ui_preferences):
        """App.theme VALIDATES against available_themes and raises
        InvalidThemeError on a name it does not know, so a store written by a
        build whose themes have since changed would be a crash at mount rather
        than a preference nobody can honour."""
        isolate_ui_preferences.write_text(json.dumps(
            {"version": 1, "theme": "retired-theme", "settings_theme": None}),
            encoding="utf-8")

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app.theme == "dark-plain"


    @pytest.mark.asyncio
    @pytest.mark.parametrize("content", [
        "{not json at all",
        "[]",
        '{"version": 99, "theme": "ember", "settings_theme": null}',
        '{"version": 1, "settings_theme": null}',
    ])
    async def test_an_unreadable_preference_store_is_ignored(self,
            isolate_ui_preferences, content):
        """Fails soft in every direction: the worst consequence of forgetting
        a colour scheme is mounting on the configured one. The trust store
        fails CLOSED for a security reason; there is no such property here."""
        isolate_ui_preferences.write_text(content, encoding="utf-8")

        app = VenastineApp("ANTHROPIC", "test-model", {"tui": {"theme": "paper"}})
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app.theme == "paper"


    @pytest.mark.asyncio
    async def test_mounting_without_choosing_a_theme_writes_nothing(self,
            isolate_ui_preferences):
        """App.theme is a Reactive with init on, so its watcher fires during
        mount as well as on a choice. Without the _theme_persisting guard
        every launch would record the theme it merely restored, and a default
        would become indistinguishable from a decision."""
        app = VenastineApp("ANTHROPIC", "test-model", {"tui": {"theme": "paper"}})
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app.theme == "paper"

        assert not isolate_ui_preferences.exists()


    @pytest.mark.asyncio
    async def test_a_failed_save_still_switches_the_theme_and_claims_nothing(self,
            mocker):
        """A write that cannot land must not cost the user the switch, and
        must not be reported as remembered -- the WARNING
        preferences.remember_theme logs reaches the transcript through TranscriptLogHandler, so saying
        nothing here is neither silent nor a duplicate."""
        mocker.patch("tui.app.preferences.remember_theme", return_value=False)

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "/theme ember"
            await pilot.press("enter")
            await pilot.pause()
            assert app.theme == "ember"
            assert not [t for _role, t in app._transcript._entries
                        if "Remembered" in t], \
                "a save that failed was reported as a save that worked"


    def test_remember_reports_a_write_it_could_not_make(self, tmp_path, mocker):
        """The store level of the same fact. A file where the directory should
        be is the cheapest real OSError to produce, and it has to come back as
        False rather than out of the TUI as an exception."""
        from tui import preferences

        blocker = tmp_path / "not-a-directory"
        blocker.write_text("", encoding="utf-8")
        mocker.patch.object(preferences, "store_path",
                            lambda: str(blocker / "ui_preferences.json"))

        assert preferences.remember_theme("ember", None) is False
        assert preferences.load_theme() is None
        assert preferences.remember_model("ANTHROPIC", "m", None, None) is False
        assert preferences.load_model() is None


    # ---------------------------------------------------------------------------
    #
    # §43 (RM3/RM4). The same feature, one preference along: the pair chosen
    # with /model is the pair the next launch mounts on. Same store, same
    # staleness rule, same refusal to write settings.json -- and here that
    # refusal has a second reason, since the project copy of that file lives
    # inside D17's trust content hash.


    @pytest.mark.asyncio
    async def test_model_command_is_remembered_for_the_next_launch(self,
            isolate_ui_preferences):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "/model ANTHROPIC chosen-model"
            await pilot.press("enter")
            await pilot.pause()
            assert app.model == "chosen-model"
            assert [t for _role, t in app._transcript._entries
                    if "Remembered" in t], "the save was never confirmed"

        stored = json.loads(isolate_ui_preferences.read_text(encoding="utf-8"))
        assert stored["provider"] == "ANTHROPIC"
        assert stored["model"] == "chosen-model"
        assert stored["settings_provider"] is None
        assert stored["settings_model"] is None, \
            "settings.json named no default_model, and that has to be recorded " \
            "as a fact rather than as the resolved default"

        nextrun = VenastineApp("ANTHROPIC", "test-model", {})
        async with nextrun.run_test() as pilot:
            assert nextrun.model == "chosen-model"
            assert nextrun.provider_name == "ANTHROPIC"
            assert any("(remembered)" in t
                       for _role, t in nextrun._transcript._entries), \
                "a restored pair has to say where it came from (#138)"


    @pytest.mark.asyncio
    async def test_a_remembered_pair_is_restored_whole(self, isolate_ui_preferences):
        """A model name is meaningless against the wrong provider, so the
        record is a pair and it is restored whole or not at all."""
        isolate_ui_preferences.write_text(json.dumps(
            {"version": 1, "provider": "OPENAI", "model": "gpt-5.1",
             "settings_provider": None, "settings_model": None}),
            encoding="utf-8")

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test():
            assert (app.provider_name, app.model) == ("OPENAI", "gpt-5.1")


    @pytest.mark.asyncio
    async def test_editing_default_model_re_asserts_it(self, isolate_ui_preferences):
        """The staleness rule. A remembered pair outranks settings.json only
        while settings.json still says what it said when the pair was
        chosen."""
        isolate_ui_preferences.write_text(json.dumps(
            {"version": 1, "provider": "ANTHROPIC", "model": "old-choice",
             "settings_provider": None, "settings_model": "was-this"}),
            encoding="utf-8")

        app = VenastineApp("ANTHROPIC", "is-now-this",
                           {"default_model": "is-now-this"})
        async with app.run_test():
            assert app.model == "is-now-this"


    @pytest.mark.asyncio
    async def test_adding_default_model_to_settings_re_asserts_it(self,
            isolate_ui_preferences):
        """The half that catches a collapsed None. `settings_model: null` --
        "settings.json named no default_model when this was chosen" -- has to
        stay distinguishable from an explicit value, or ADDING the key
        becomes a silent no-op while CHANGING one still works."""
        isolate_ui_preferences.write_text(json.dumps(
            {"version": 1, "provider": "ANTHROPIC", "model": "old-choice",
             "settings_provider": None, "settings_model": None}),
            encoding="utf-8")

        app = VenastineApp("ANTHROPIC", "named-in-settings",
                           {"default_model": "named-in-settings"})
        async with app.run_test():
            assert app.model == "named-in-settings"


    @pytest.mark.asyncio
    async def test_a_remembered_provider_that_is_gone_falls_back(self,
            isolate_ui_preferences, mocker):
        """/model's own unknown-provider refusal, applied at mount.
        api_initialization would otherwise raise on the first turn, a long
        way from the providers.json edit that caused it."""
        mocker.patch("credentials.load_provider_data",
                     return_value={"ANTHROPIC": {"API_KEY": "x"}})
        isolate_ui_preferences.write_text(json.dumps(
            {"version": 1, "provider": "RETIRED", "model": "gone",
             "settings_provider": None, "settings_model": None}),
            encoding="utf-8")

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test():
            assert (app.provider_name, app.model) == ("ANTHROPIC", "test-model")


    @pytest.mark.asyncio
    async def test_a_launch_flag_outranks_a_remembered_pair(self,
            isolate_ui_preferences):
        """--provider/--model is an instruction about this launch. main has
        already collapsed the flags into the resolved pair by the time the
        app is built, which is why cli_pinned has to be passed separately."""
        isolate_ui_preferences.write_text(json.dumps(
            {"version": 1, "provider": "OPENAI", "model": "gpt-5.1",
             "settings_provider": None, "settings_model": None}),
            encoding="utf-8")

        app = VenastineApp("ANTHROPIC", "named-on-the-command-line", {},
                           cli_pinned=True)
        async with app.run_test():
            assert app.model == "named-on-the-command-line"
            assert app.provider_name == "ANTHROPIC"


    @pytest.mark.asyncio
    async def test_a_failed_save_still_switches_the_model_and_claims_nothing(self,
            mocker):
        mocker.patch("tui.app.preferences.remember_model", return_value=False)

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "/model ANTHROPIC chosen-model"
            await pilot.press("enter")
            await pilot.pause()
            assert app.model == "chosen-model"
            assert not [t for _role, t in app._transcript._entries
                        if "Remembered" in t], \
                "a save that failed was reported as a save that worked"


    def test_the_two_records_share_a_file_without_clobbering_each_other(self,
            isolate_ui_preferences):
        """The read-modify-write obligation. Two records, one file, written
        at different moments by different commands -- a writer that
        serialised only its own fields would drop the other's, and each half
        would look correct in its own test."""
        from tui import preferences

        assert preferences.remember_theme("ember", None) is True
        assert preferences.remember_model("OPENAI", "gpt-5.1", None, None) is True

        assert preferences.load_theme()["theme"] == "ember"
        assert preferences.load_model()["model"] == "gpt-5.1"

        assert preferences.remember_theme("matrix", "dark-plain") is True
        assert preferences.load_model()["provider"] == "OPENAI", \
            "remembering a theme forgot the model"


    def test_a_store_written_before_the_model_record_still_loads_its_theme(self,
            isolate_ui_preferences):
        """Why STORE_VERSION was not bumped: the model keys are optional, so
        an existing v1 store keeps its theme and gains the pair on the first
        /model. Bumping would have thrown every user's theme away once."""
        from tui import preferences

        isolate_ui_preferences.write_text(json.dumps(
            {"version": 1, "theme": "ember", "settings_theme": None}),
            encoding="utf-8")

        assert preferences.load_theme()["theme"] == "ember"
        assert preferences.load_model() is None
        assert preferences.remember_model("OPENAI", "gpt-5.1", None, None) is True
        assert preferences.load_theme()["theme"] == "ember"


    @pytest.mark.asyncio
    async def test_effort_command_offers_only_levels_the_model_supports(self, mocker):
        mocker.patch("tui.app.api_initialization", return_value=object())
        mocker.patch("tui.app.effort_levels_for_model", return_value=["low", "high"])

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "/effort high"
            await pilot.press("enter")
            await pilot.pause()
            assert app.effort == "high"

            app.query_one("#prompt").value = "/effort xhigh"   # not offered
            await pilot.press("enter")
            await pilot.pause()
            assert app.effort == "high", "an unsupported level must be rejected"

            app.query_one("#prompt").value = "/effort auto"
            await pilot.press("enter")
            await pilot.pause()
            assert app.effort is None


    @pytest.mark.asyncio
    async def test_effort_reaches_the_model_call(self, _mocked_loop):
        """The setting has to travel: app -> _run -> call_model_stream. Asserted
        on the call arguments rather than on the raven, because the raven can be
        right while the parameter never leaves the UI."""
        _mocked_loop.patch("core.loop.registry.approval_needed", return_value=False)
        _mocked_loop.patch("core.loop.registry.dispatch", return_value={"result": "ok"})
        stream = _mocked_loop.patch(
            "core.loop.call_model_stream",
            side_effect=make_stream_sequence(make_model_response(text="hi")),
        )

        app = VenastineApp("ANTHROPIC", "test-model", {"tui": {"effort": "high"}})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "hello"
            await pilot.press("enter")
            assert await settle(pilot, lambda: stream.called)

        # call_model_stream(client, provider, model, messages, system, tools,
        #                   temperature, effort)
        assert stream.call_args[0][7] == "high"


# ---------------------------------------------------------------------------
# ---- Quitting is a dismissal path too (review f10) ------------------------
# ---------------------------------------------------------------------------
#
# ARCHITECTURE §4.14 already states the invariant -- every permission
# dismissal path must put a boolean on the channel -- but listed only the
# modal's own paths. Exiting was the uncovered one. The worker blocks in
# Queue.get() with no timeout, Textual cannot interrupt a thread blocked
# there, and it runs thread workers on NON-daemon executor threads. So
# quitting with a prompt open left App.run() unable to return and the
# interpreter unable to exit: a hang, not an error.

class _RecordingQueue(queue.Queue):
    """A Queue that remembers what was put on it.

    The assertion has to be on the PUT, not on the turn finishing:
    App.exit() stops the message pump, so TurnFinished never arrives and
    _busy stays True whether or not the worker was released. What
    distinguishes the fix from the hang is solely whether a boolean
    reached the channel the worker is parked on.
    """

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.puts = []

    def put(self, item, *a, **kw):
        self.puts.append(item)
        super().put(item, *a, **kw)


class TestQuittingIsADismissalPathToo:
    """Review f10. A quit while a modal is open has to release the
    blocked worker, exactly as a dismissal does.
    """

    @pytest.mark.asyncio
    async def test_quitting_with_a_prompt_open_releases_the_blocked_worker(self,
            _mocked_loop, monkeypatch):
        _mocked_loop.patch("core.loop.registry.approval_needed", return_value=True)
        dispatch = _mocked_loop.patch("core.loop.registry.dispatch")
        monkeypatch.setattr("tui.app.queue.Queue", _RecordingQueue)

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "do a thing"
            await pilot.press("enter")
            assert await settle(pilot, lambda: isinstance(app.screen, PermissionScreen))

            channel = app._permission_channel
            assert channel is not None and channel.puts == []

            # NO WAIT, DELIBERATELY, and that is the assertion (batch
            # 151). `exit()` calls `_release_permission_channel()` itself,
            # before `super().exit()` -- "every exit route funnels through
            # here, which is why the release lives here rather than on the
            # quit binding alone" -- so the channel carries the boolean
            # before this call returns. There used to be a `pause()` here,
            # which was decoration: TECHNICAL_DEBT 85 read it as a
            # cross-thread wait, and the measurement says the producing
            # call is this line. Asserting with no wait at all is what
            # pins the property ARCHITECTURE 4.14 relies on -- a quit
            # dismisses the prompt synchronously, so a worker cannot be
            # left parked by a shutdown that outran it. The gesture
            # version of this test is the one that needs a predicate, and
            # says why.
            app.exit()

            assert channel.puts == [False], \
                "exit() left the worker blocked on the permission channel"

        dispatch.assert_not_called()


    @pytest.mark.asyncio
    async def test_exit_without_a_pending_prompt_is_harmless(self, _mocked_loop):
        """Control: the release must be a no-op when nothing is waiting, or
        every ordinary quit would push a stray value onto a dead channel."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app._permission_channel is None
            app.exit()
            await pilot.pause()


# ---------------------------------------------------------------------------
# ---- Effort: validated, and never on the UI thread (f11, f42, f46) -------
# ---------------------------------------------------------------------------


class TestEffortIsValidatedOffTheUIThread:
    """f11, f42, f46. The level is validated before it is used, and the
    validation never runs where it would block the UI.
    """

    def test_unknown_effort_level_renders_by_name_without_a_bar(self):
        """Levels are discovered at runtime from the Models API, so one
        outside the hardcoded table is reachable. Drawing it with "low"'s
        single bar misreported its rank as the least-effort setting, while
        the module comment promised the neutral display."""
        from tui import ravens

        assert ravens.effort_raven(None) == "<o)~ auto"
        assert "▁▁▁" in ravens.effort_raven("low")
        unknown = ravens.effort_raven("minimal")
        assert "minimal" in unknown
        assert "▁" not in unknown


    @pytest.mark.asyncio
    async def test_persisted_effort_is_validated_at_mount(self, mocker):
        """A stale or mistyped tui.effort was trusted as-is and sent on every
        turn -- unlike the sibling tui.theme, which gets themes.resolve()'s
        fallback in the same constructor."""
        mocker.patch("tui.app.api_initialization", return_value=object())
        mocker.patch("tui.app.effort_levels_for_model", return_value=["low", "high"])

        app = VenastineApp("ANTHROPIC", "test-model", {"tui": {"effort": "xhigh"}})
        async with app.run_test() as pilot:
            assert await settle(pilot, lambda: app.effort is None), \
                "an unusable persisted effort was kept"


    @pytest.mark.asyncio
    async def test_valid_persisted_effort_survives_validation(self, mocker):
        """Control: the check must not clear a level the model does accept."""
        mocker.patch("tui.app.api_initialization", return_value=object())
        mocker.patch("tui.app.effort_levels_for_model", return_value=["low", "high"])

        app = VenastineApp("ANTHROPIC", "test-model", {"tui": {"effort": "high"}})
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.pause()
            assert app.effort == "high"


    @pytest.mark.asyncio
    async def test_effort_lookup_does_not_block_the_ui_thread(self, mocker):
        """/effort made a synchronous Models API call (SDK default timeout:
        600s) on the UI thread, freezing the whole app until it returned.
        Asserted by holding the lookup open and checking the app still
        responds -- a test that only checked the final level would pass
        against the frozen version."""
        import threading
        import time

        release = threading.Event()

        def slow_lookup(*a, **kw):
            release.wait(timeout=10)
            return ["low", "high"]

        mocker.patch("tui.app.api_initialization", return_value=object())
        mocker.patch("tui.app.effort_levels_for_model", side_effect=slow_lookup)

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "/effort high"

            # The measurement IS the assertion. Run inline, the command still
            # completes and still sets the level -- it just does it after the
            # UI has been frozen for the whole call, so only elapsed time
            # distinguishes the two implementations.
            started = time.monotonic()
            await pilot.press("enter")
            elapsed = time.monotonic() - started
            assert elapsed < 3.0, \
                f"/effort blocked the UI thread for {elapsed:.1f}s"

            # And the UI is genuinely live while the lookup is outstanding.
            app.query_one("#prompt").value = "still alive"
            await pilot.pause()
            assert app.query_one("#prompt").value == "still alive"

            release.set()
            assert await settle(pilot, lambda: app.effort == "high"), \
                "the effort change never landed"


# ---------------------------------------------------------------------------
# ---- Logging must not scribble on the rendered screen ---------------------
# ---------------------------------------------------------------------------
#
# main.py attaches a stderr handler at startup and nothing detached it, so
# every WARNING painted directly over Textual's screen -- on top of the
# input bar, behind the panels, gone at the next repaint. Dropping stderr
# for the TUI fixes the corruption; routing WARNING+ into the transcript
# is the other half, or the warnings would simply become invisible.


class TestLoggingMustNotScribbleOnTheScreen:
    """A log record reaches the transcript in its own role, and nothing
    writes to the terminal behind Textual's back.
    """

    @pytest.mark.asyncio
    async def test_a_warning_reaches_the_transcript_in_the_warning_role(self):
        """Batch 41 (X2). This used to patch write_system and assert only
        that the line ARRIVED -- which it did, in `system`: dim italic, the
        same style as the mount banner. `themes.role_styles` had carried a
        `warning` colour since §26 and no transcript line had ever used it,
        so the handler that exists to make warnings visible was delivering
        them in the one role that reads as narration.

        The role is asserted beside the text now, because arriving and
        arriving legibly are two different claims.
        """
        import logging

        written = []
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app._transcript.write_role = \
                lambda role, text: written.append((role, text))
            logging.getLogger("core.compaction").warning(
                "No context window known for model 'x'")
            assert await settle(
                pilot,
                lambda: any("context window" in t for _r, t in written)), \
                "a WARNING never reached the transcript"

        assert any(role == "warning" and text.startswith("[warning]")
                   for role, text in written), \
            f"a WARNING arrived as {[r for r, _ in written]} -- the level must be visible in BOTH the label and the colour"


    @pytest.mark.asyncio
    async def test_info_is_not_routed_to_the_transcript(self):
        """The control. INFO in a chat transcript is noise, and the rotating
        file already has it at full detail with timestamps."""
        import logging

        written = []
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            # write_role, not write_system: since batch 41 every routed
            # record goes through the role path, and patching the old one
            # would make this control pass by watching a method logging no
            # longer calls -- vacuously, which is the one failure mode a
            # control test has.
            app._transcript.write_role = \
                lambda role, text: written.append((role, text))
            logging.getLogger("core.compaction").info("cache hit")
            await pump(pilot, 10)

        assert not any("cache hit" in t for _r, t in written)


    @pytest.mark.asyncio
    async def test_an_error_renders_as_an_error(self):
        """The other half of X2's branch. Collapsing write_error and
        write_system into one write_role() call must not quietly demote an
        ERROR: write_role("error", ...) and write_error() render
        identically, and this is what says so."""
        import logging

        errors = []
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app._transcript.write_role = \
                lambda role, text: errors.append((role, text))
            logging.getLogger("tools.registry").error("tool exploded")
            assert await settle(
                pilot,
                lambda: any(role == "error" and "tool exploded" in text
                            for role, text in errors))


    @pytest.mark.asyncio
    async def test_a_routed_error_carries_its_exceptions_reason(self):
        """Batch 91. `logger.exception("Tool %s raised; returning it as an error
        result.", name)` puts the cause in exc_info ALONE, so the transcript said
        a spawn had failed and never why -- and the why was "The service is
        temporarily unavailable", which would have answered the question on
        sight. One line of it, not the traceback: the log file keeps that."""
        import logging

        errors = []
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app._transcript.write_role = \
                lambda role, text: errors.append((role, text))
            try:
                raise RuntimeError("The service is temporarily unavailable.")
            except RuntimeError:
                logging.getLogger("tools.registry").exception(
                    "Tool spawn_subagent raised; returning it as an error result.")
            assert await settle(
                pilot, lambda: any("spawn_subagent" in t for _r, t in errors))

        role, text = next((r, t) for r, t in errors if "spawn_subagent" in t)
        assert role == "error"
        assert text.endswith(
            "(RuntimeError: The service is temporarily unavailable.)"), text
        assert "Traceback" not in text


    @pytest.mark.asyncio
    async def test_a_routed_line_is_redacted_like_the_log_file(self):
        """Batch 91. The log FILE has been redacted at its formatter since #132,
        and this handler posted the raw message beside it -- so a warning
        interpolating a URL or an exception reached the screen with its key
        intact. Both routes a secret can take are covered: the message's own
        arguments, and the exception text the handler now appends.

        THE VENDOR-TOKEN HALF, and batch 144 is why that is worth saying.
        `sk-ant-...` is matched by `redact_secrets` alone, so this test
        passed against a handler applying the seven vendor patterns and
        nothing else -- which is exactly what it was applying while three
        credential SHAPES, and the harness's own stored value, reached the
        screen. "Both routes a secret can take" was true about the two
        ROUTES and said nothing about the vocabulary either route used. The
        test below is the discriminating case.
        """
        import logging

        key = "sk-ant-api03-" + "b" * 32
        written = []
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app._transcript.write_role = \
                lambda role, text: written.append((role, text))
            logging.getLogger("tools.builtin.fetch_url").warning(
                "fetch_url failed for https://x.test/?key=%s", key)
            try:
                raise RuntimeError(f"rejected {key}")
            except RuntimeError:
                logging.getLogger("tools.registry").exception(
                    "Tool fetch_url raised; returning it as an error result.")
            assert await settle(
                pilot,
                lambda: sum("[REDACTED]" in t for _r, t in written) >= 2)

        assert not any(key in text for _role, text in written)


    @pytest.mark.asyncio
    async def test_every_shared_redaction_case_is_redacted_here_too(self):
        """BATCH 145. The three tests around this one are pilots: one case
        per vocabulary, with the literal written out here.

        That is how this sink came to be a vocabulary behind the log file
        in the first place -- S07-09's finding is that one `sk-ant-` value
        between three tests cannot discriminate, and a restated literal is
        the same defect one step later: a case added to `REDACTION_CASES`
        for the log file and for tool output does not arrive here. So the
        list is READ, and every row in it has to survive the trip.

        One pilot session for the whole list rather than one per row. The
        app is not what varies; the case is, and this file is already the
        suite's slowest.
        """
        import logging

        from tests.conftest import REDACTION_CASES

        written = []
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app._transcript.write_role = (
                lambda role, text: written.append((role, text)))
            for label, source, _needle in REDACTION_CASES:
                logging.getLogger("tools.builtin.fetch_url").warning(
                    "fetch_url failed for %s", source)
            assert await settle(
                pilot, lambda: len(written) >= len(REDACTION_CASES))

        drawn = " ".join(text for _role, text in written)
        leaked = [label for label, _source, needle in REDACTION_CASES
                  if needle in drawn]
        assert not leaked, (
            "these shared cases reached the screen in cleartext while the "
            "log file redacted them: %r" % (leaked,))
        assert drawn.count("[REDACTED]") >= len(REDACTION_CASES), (
            "fewer marks than cases, so at least one case was dropped "
            "rather than redacted")

    @pytest.mark.asyncio
    async def test_a_credential_with_no_vendor_prefix_is_redacted_too(self):
        """The case the test above could not see (batch 144).

        `_redact_credential_shapes` is the only thing in this project that
        matches a credential with no vendor prefix, and it had exactly one
        caller -- `redact_output_text`, the tool-output path. This handler
        called `redact_secrets`, so the same string was redacted on its way
        to the model and drawn on screen in cleartext on its way to the
        user. Measured through the real `configure_logging`: four of issue
        #167's seven cases redacted here, three not.

        `fetch_url` logs the URL it failed on BY DESIGN -- its own comment
        names this redaction as the sink-side guard for a URL carrying
        userinfo. Since batch 266 that line is INFO and no longer reaches
        this handler; the WARNING here stands in for any warning that
        names a URL, which still does.
        """
        import logging

        written = []
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app._transcript.write_role = \
                lambda role, text: written.append((role, text))
            logging.getLogger("tools.builtin.fetch_url").warning(
                "fetch_url failed for %s",
                "https://bob:s3cr3t-in-a-url@gems.example/v1")
            assert await settle(
                pilot, lambda: any("gems.example" in t for _r, t in written))

        assert not any("s3cr3t-in-a-url" in text for _role, text in written), (
            f"the password in the URL's userinfo reached the screen: "
            f"{written}")
        assert any("[REDACTED]" in text for _role, text in written)

    @pytest.mark.asyncio
    async def test_a_live_stored_value_is_redacted_on_screen(self, monkeypatch):
        """The SS61 half, which this sink had NO value redaction for at all.

        `redact_live_values` is the one pass the decision record calls
        unconditional, and `tui/app.py` applied it nowhere: the harness's
        own stored value -- a value this process put into a subprocess and
        got back out -- was drawn on screen verbatim while `app.log`
        redacted it. One vocabulary worse than the log, which is how the
        report put it.
        """
        import logging

        from security import secrets as harness_secrets

        monkeypatch.setattr(
            harness_secrets, "redact_live_values",
            lambda text: text.replace("hunter2-value", "[REDACTED]"))

        written = []
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app._transcript.write_role = \
                lambda role, text: written.append((role, text))
            logging.getLogger("security.sandbox").warning(
                "sudo on %s failed with %s", "build-host", "hunter2-value")
            assert await settle(
                pilot, lambda: any("build-host" in t for _r, t in written))

        assert not any("hunter2-value" in text for _role, text in written), (
            f"the harness's own stored value reached the screen: {written}")

    @pytest.mark.asyncio
    async def test_the_handler_is_detached_when_the_app_unmounts(self):
        """The handler holds a reference to the app. Leaving it on the root
        logger keeps a dead app alive and, across this suite, stacks one
        handler per App instance -- so the last test in the file would post
        to thirty dead apps."""
        import logging

        from tui.app import TranscriptLogHandler

        before = [h for h in logging.getLogger().handlers
                  if isinstance(h, TranscriptLogHandler)]

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            during = [h for h in logging.getLogger().handlers
                      if isinstance(h, TranscriptLogHandler)]
            assert len(during) == len(before) + 1, "the handler was never attached"

        after = [h for h in logging.getLogger().handlers
                 if isinstance(h, TranscriptLogHandler)]
        assert len(after) == len(before), "the handler outlived its app"


class TestEventsUnderAnOpenModal:
    """A permission_request event is posted BEFORE the worker pushes the
    modal it announces (post_message only enqueues for a later pump;
    the push is a direct loop callback), so the first gated call of a
    session was handled with a modal already active -- and died in
    refresh_usage_line with NoMatches, taking the app down over a
    usage-line repaint. UsageLine and RavenPanel are held at mount for
    the transcript's reason (batch 66); this drives all three event
    shapes through a mounted app with a modal on top."""

    @pytest.mark.asyncio
    async def test_a_retraction_event_reaches_the_transcript(self):
        """Batch 113 (TECHNICAL_DEBT 25). The loop announces a retry of a
        call that had already drawn; the app has to route that to the
        widget that can take the rows back, and to nothing else.

        Here rather than in test_live_output.py for this file's rule: the
        widget's own behaviour is pinned over there, and what is checked
        here is that an event of this shape arriving at `on_loop_event`
        actually lands.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            app.post_message(LoopEventMessage(
                LoopEvent(token_delta="half an answer that died.\n")))
            assert await settle(
                pilot,
                lambda: any(role == "assistant"
                            for role, _t in app._transcript._entries)), \
                "the answer never reached the transcript"

            app.post_message(LoopEventMessage(LoopEvent(retract={
                "text": "interrupted; retrying, attempt 2 of 3",
                "attempt": 2, "attempts": 3})))
            assert await settle(
                pilot,
                lambda: any("retrying" in t
                            for _r, t in app._transcript._entries)), \
                "the retraction line never landed"
            assert not any(role == "assistant"
                           for role, _t in app._transcript._entries), \
                "the dead attempt is still in the entry log"

    @pytest.mark.asyncio
    async def test_loop_events_land_while_a_modal_is_open(self):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            app._memory = SimpleNamespace(billed_tokens=118_000,
                                          last_input_tokens=41_000,
                                          input_tokens_estimated=False)
            app.push_screen(PermissionScreen("shell", {"command": "ls"}))
            assert await settle(
                pilot, lambda: isinstance(app.screen, PermissionScreen)), \
                "the modal never opened"
            app.post_message(LoopEventMessage(LoopEvent(token_delta="hi ")))
            app.post_message(LoopEventMessage(LoopEvent(tool_call_start={
                "id": "c1", "name": "spawn_subagent",
                "input": {"agent_name": "explore", "task": "t"}})))
            app.post_message(LoopEventMessage(LoopEvent(permission_request={
                "tool_name": "spawn_subagent", "params": {},
                "notice": None, "rationale": None, "headline": None})))
            assert await settle(
                pilot,
                lambda: any("spawn_subagent" in t
                            for _r, t in app._transcript._entries)), \
                "a tool line posted under a modal never landed -- an " \
                "exception out of the handler takes the app down"
            # Held, not queried: query_one searches the ACTIVE screen,
            # which is the modal until it is dismissed below.
            body = app._usage_line.content.plain
            assert "billed 118k" in body and "ctx 41k" in body, body
            app.screen.dismiss(False)
            await pilot.pause()

        assert app._transcript._entries, "nothing survived the modal"

    @pytest.mark.asyncio
    async def test_sidebar_refreshes_land_while_a_modal_is_open(self):
        """The same class one widget over: refresh_goal_banner and
        refresh_todo_panel run off notice events and resume paths, and
        on_pipeline_event_message touches the progress widget while an
        attended-review modal can be open. All three are held at mount
        now; this posts nothing and calls them directly with a modal on
        top, which is exactly what the event paths do."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            app._memory = SimpleNamespace(extra={
                "goal": "ship it",
                "todos": [{"content": "write it", "status": "pending"}]})
            app.push_screen(PermissionScreen("shell", {"command": "ls"}))
            assert await settle(
                pilot, lambda: isinstance(app.screen, PermissionScreen)), \
                "the modal never opened"
            app.refresh_goal_banner()
            app.refresh_todo_panel()
            # Held, not queried: the assertions below must read through
            # the same refs the refreshes wrote through, and a query
            # would raise under the modal -- which is the defect.
            assert app._goal_banner.goal == "ship it"
            assert app._todo_panel.todos == [
                {"content": "write it", "status": "pending"}]
            assert app._research_progress is app._progress_widget
            app.screen.dismiss(False)
            await pilot.pause()

    @pytest.mark.asyncio
    async def test_loop_events_leave_debug_breadcrumbs(self, caplog):
        """Batch 78. The spawn crash needed two facts -- which event was
        handled, and whether a modal was on top -- and neither shell
        recorded either. Kind flags plus screen depth, never payloads;
        off by default so the per-token hot path pays one predicate."""
        import logging

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            with caplog.at_level(logging.DEBUG, logger="tui.app"):
                app.post_message(LoopEventMessage(LoopEvent(
                    token_delta="hi ",
                    tool_call_start={"id": "c1", "name": "shell",
                                     "input": {}})))
                assert await settle(
                    pilot,
                    lambda: any("loop event" in r.getMessage()
                                for r in caplog.records)), \
                    "no breadcrumb for a handled loop event"

        kinds = [r.getMessage() for r in caplog.records
                 if "loop event" in r.getMessage()]
        assert any("token" in k and "call" in k for k in kinds), kinds
        assert any("1 screen(s)" in k for k in kinds), kinds

    @pytest.mark.asyncio
    async def test_no_breadcrumbs_at_the_default_level(self, caplog):
        """The control: DEBUG lines must not reach the default log, or
        every token of every turn doubles the file for no reader."""
        import logging

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            with caplog.at_level(logging.INFO, logger="tui.app"):
                app.post_message(LoopEventMessage(
                    LoopEvent(token_delta="hi ")))
                await pump(pilot, 5)

        assert not [r for r in caplog.records
                    if "loop event" in r.getMessage()]

    @pytest.mark.asyncio
    async def test_a_modal_round_trip_leaves_push_and_answer(self, caplog):
        """The other half of the ordering story: which question went on
        screen, and that it was answered rather than timed out. Screen
        type only -- params and answers stay out of the file."""
        import logging
        import threading

        from tui.screens import ConfirmScreen

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            with caplog.at_level(logging.DEBUG, logger="tui.app"):
                worker = threading.Thread(
                    target=lambda: app._blocking_modal(
                        ConfirmScreen("T", "B", "Yes"),
                        on_timeout=lambda screen: None),
                    daemon=True)
                worker.start()
                assert await settle(
                    pilot,
                    lambda: isinstance(app.screen, ConfirmScreen)), \
                    "the modal never opened"
                app.screen.dismiss(True)
                # Poll, never join: the dismissal callback travels the
                # message pump, and a blocking join would starve the very
                # loop that has to deliver it -- hanging the test for the
                # join's whole timeout instead of failing it.
                assert await settle(pilot, lambda: not worker.is_alive()), \
                    "the ask never returned"
                worker.join(timeout=5)

        pushed = [r.getMessage() for r in caplog.records
                  if "modal pushed" in r.getMessage()]
        answered = [r.getMessage() for r in caplog.records
                    if "modal answered" in r.getMessage()]
        assert pushed == ["modal pushed: ConfirmScreen"], pushed
        assert answered == ["modal answered: ConfirmScreen"], answered


class TestWhatTheLogKeepsWhenSomethingFails:
    """The other half of the same rule: an unhandled UI error, a dead
    worker and a failing handler each leave a record AND leave the
    app standing.
    """

    @pytest.mark.asyncio
    async def test_an_unhandled_ui_error_is_logged_before_textual_reports_it(self, caplog):
        """Batch 78. Textual reports message-handler panics to the error
        console only -- the NoMatches that took the app down left nothing in
        logs/app.log, and the exit screen's `textual run --dev` note does not
        apply to an app launched from main.py. The override logs through the
        redacting formatter first, then delegates: the pilot re-raise below
        is super()'s behaviour, kept, and the test would pass vacuously
        without it -- a logged record for an error that never surfaced would
        prove the wrong thing."""
        import logging

        app = VenastineApp("ANTHROPIC", "test-model", {})
        with caplog.at_level(logging.CRITICAL, logger="tui.app"):
            with pytest.raises(ValueError, match="boom"):
                async with app.run_test() as pilot:
                    await pilot.pause()
                    app._handle_exception(ValueError("boom"))

        assert any("Unrecoverable UI error" in r.getMessage()
                   for r in caplog.records), \
            "an unhandled UI error left no record in the log"


    @pytest.mark.asyncio
    async def test_a_dead_worker_leaves_a_traceback_in_the_log(self, caplog):
        """Batch 78. on_worker_state_changed toasted worker deaths and logged
        nothing -- and on_turn_finished renders message.error into the
        transcript without recording it either, so a parked-worker cascade
        like the modal crash's was only recoverable from memory. The handler
        every run_worker shares is the single logging site."""
        import logging

        from textual.worker import WorkerState

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            with caplog.at_level(logging.ERROR, logger="tui.app"):
                app.on_worker_state_changed(SimpleNamespace(worker=SimpleNamespace(
                    state=WorkerState.ERROR, error=ValueError("worker blew up"),
                    name="agent-turn")))

        matching = [r for r in caplog.records
                    if "agent-turn" in r.getMessage()
                    and "worker blew up" in r.getMessage()]
        assert matching, "a dead worker left no record in the log"
        assert matching[0].exc_info is not None, \
            "the record names the failure but carries no traceback"


    @pytest.mark.asyncio
    async def test_a_research_workers_failure_is_not_printed_twice(self, caplog):
        """Issue 499. The research worker prints its own failure, and then
        the re-raise reached on_worker_state_changed, which logged it again
        into the transcript. Records for workers that print their own
        failure are marked already_shown, so the transcript keeps only
        the first copy while the log record -- with its traceback -- is
        kept."""

        import logging

        from textual.worker import WorkerState

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            with caplog.at_level(logging.ERROR, logger="tui.app"):
                app.on_worker_state_changed(SimpleNamespace(worker=SimpleNamespace(
                    state=WorkerState.ERROR, error=ValueError("boom"),
                    name="research")))
            await pump(pilot, 5)
            matching = [r for r in caplog.records
                        if "research" in r.getMessage()
                        and "boom" in r.getMessage()]
            assert matching, "a dead worker left no record in the log"
            assert matching[0].exc_info is not None, \
                "the record names the failure but carries no traceback"
            assert "[error] Worker 'research' failed: boom" not in \
                [e.plain for e in app._transcript._entries]


    @pytest.mark.asyncio
    async def test_an_agent_turn_workers_failure_is_not_printed_twice(self, caplog):
        """Issue 499. The agent-turn worker prints its own failure, so a
        record for it is marked already_shown in on_worker_state_changed
        and skipped by TranscriptLogHandler.emit: the transcript keeps
        only the first copy while the log record -- with its traceback --
        is kept."""

        import logging

        from textual.worker import WorkerState

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            with caplog.at_level(logging.ERROR, logger="tui.app"):
                app.on_worker_state_changed(SimpleNamespace(worker=SimpleNamespace(
                    state=WorkerState.ERROR, error=ValueError("boom"),
                    name="agent-turn")))
            await pump(pilot, 5)
            matching = [r for r in caplog.records
                        if "agent-turn" in r.getMessage()
                        and "boom" in r.getMessage()]
            assert matching, "a dead worker left no record in the log"
            assert matching[0].exc_info is not None, \
                "the record names the failure but carries no traceback"
            assert "[error] Worker 'agent-turn' failed: boom" not in \
                [e.plain for e in app._transcript._entries]


    @pytest.mark.asyncio
    async def test_a_one_shot_workers_failure_is_not_printed_twice(self, caplog):
        """Issue 499. The one-shot worker prints its own failure, so a
        record for it is marked already_shown in on_worker_state_changed
        and skipped by TranscriptLogHandler.emit: the transcript keeps
        only the first copy while the log record -- with its traceback --
        is kept."""

        import logging

        from textual.worker import WorkerState

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            with caplog.at_level(logging.ERROR, logger="tui.app"):
                app.on_worker_state_changed(SimpleNamespace(worker=SimpleNamespace(
                    state=WorkerState.ERROR, error=ValueError("boom"),
                    name="one-shot")))
            await pump(pilot, 5)
            matching = [r for r in caplog.records
                        if "one-shot" in r.getMessage()
                        and "boom" in r.getMessage()]
            assert matching, "a dead worker left no record in the log"
            assert matching[0].exc_info is not None, \
                "the record names the failure but carries no traceback"
            assert "[error] Worker 'one-shot' failed: boom" not in \
                [e.plain for e in app._transcript._entries]


    @pytest.mark.asyncio
    async def test_a_doctor_workers_failure_still_reaches_the_transcript(self, caplog):
        """Issue 499. The doctor worker prints nothing of its own, so its
        record is not marked already_shown and the failure still reaches
        the transcript -- the control case for the workers that do print
        their own failure."""

        import logging

        from textual.worker import WorkerState

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            with caplog.at_level(logging.ERROR, logger="tui.app"):
                app.on_worker_state_changed(SimpleNamespace(worker=SimpleNamespace(
                    state=WorkerState.ERROR, error=ValueError("boom"),
                    name="doctor")))
            await pump(pilot, 5)
            matching = [r for r in caplog.records
                        if "doctor" in r.getMessage()
                        and "boom" in r.getMessage()]
            assert matching, "a dead worker left no record in the log"
            assert matching[0].exc_info is not None, \
                "the record names the failure but carries no traceback"
            assert "[error] Worker 'doctor' failed: boom" in \
                [e.plain for e in app._transcript._entries]


    @pytest.mark.asyncio
    async def test_a_handler_failure_cannot_take_the_app_down(self):
        """emit() runs wherever the logging happened -- a research worker
        thread, the MCP bridge thread. A logging handler that raises inside a
        message pump would kill the app over a diagnostic."""
        import logging

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app._log_handler._app = None          # force emit() to blow up
            logging.getLogger("core.compaction").warning("boom")
            await pump(pilot, 5)
            # Still live and still handling input.
            app.query_one("#prompt").value = "alive"
            await pilot.pause()
            assert app.query_one("#prompt").value == "alive"


# ---------------------------------------------------------------------------
# ---- /model: switching provider and model mid-session ---------------------
# ---------------------------------------------------------------------------
#
# The TUI could only be pointed at a provider by relaunching it, so a user
# with no key for config.MODEL_NAME's provider could not reach the shell at
# all without editing a file. Driven through the pilot like /theme and
# /effort: a handler called by hand proves the function works, not that the
# app dispatches to it.

_TWO_PROVIDERS = {
    "ANTHROPIC": {"API_KEY": "k", "is_v1_compatible": False},
    "OPENAI": {"API_KEY": "k", "is_v1_compatible": True},
    "LOCAL": {"API_KEY": "", "is_v1_compatible": True},   # no key on purpose
}


class TestSwitchingProviderAndModelMidSession:
    """/model, and what it carries across the switch."""

    @pytest.mark.asyncio
    async def test_model_switches_the_model_and_keeps_the_provider(self, mocker):
        mocker.patch("credentials.load_provider_data", return_value=_TWO_PROVIDERS)

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "/model claude-opus-4"
            await pilot.press("enter")
            await pilot.pause()

        assert app.model == "claude-opus-4"
        assert app.provider_name == "ANTHROPIC", "one argument must not move provider"


    @pytest.mark.asyncio
    async def test_model_switches_both_when_given_a_provider(self, mocker):
        """The case the command exists for: the default provider has no key."""
        mocker.patch("credentials.load_provider_data", return_value=_TWO_PROVIDERS)

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "/model openai gpt-4o"
            await pilot.press("enter")
            await pilot.pause()

        assert (app.provider_name, app.model) == ("OPENAI", "gpt-4o"), \
            "the provider name must be upper-cased to match providers.json"


    @pytest.mark.asyncio
    async def test_an_unknown_provider_changes_nothing(self, mocker):
        """api_initialization raises the same ValueError on the next turn, a
        long way from the typo that caused it."""
        mocker.patch("credentials.load_provider_data", return_value=_TWO_PROVIDERS)

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "/model OPENAOI gpt-4o"
            await pilot.press("enter")
            await pilot.pause()

        assert (app.provider_name, app.model) == ("ANTHROPIC", "claude-sonnet-5")


    @pytest.mark.asyncio
    async def test_a_provider_with_no_key_warns_but_still_switches(self, mocker):
        """WARN, not refuse. An OpenAI-compatible endpoint running locally
        legitimately needs no key, so refusing would block a real
        configuration — but a hosted provider will fail auth on every call,
        and finding that out one turn later is the worse trade."""
        mocker.patch("credentials.load_provider_data", return_value=_TWO_PROVIDERS)
        written = []

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        async with app.run_test() as pilot:
            mocker.patch.object(type(app._transcript), "write_error",
                                side_effect=lambda self, t: written.append(t),
                                autospec=True)
            app.query_one("#prompt").value = "/model LOCAL my-local-model"
            await pilot.press("enter")
            await pilot.pause()

        assert (app.provider_name, app.model) == ("LOCAL", "my-local-model")
        assert any("no API_KEY" in line for line in written), \
            "switching to a keyless provider said nothing about it"


    @pytest.mark.asyncio
    async def test_model_is_refused_mid_turn(self, _mocked_loop, mocker):
        """Swapping under a running worker leaves the transcript claiming one
        model while the thread records another — the same guard /new,
        /research and the thread picker use."""
        mocker.patch("credentials.load_provider_data", return_value=_TWO_PROVIDERS)
        from tui.app import _cmd_model

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        async with app.run_test() as pilot:
            app._busy = True
            _cmd_model(app, "OPENAI gpt-4o")
            await pilot.pause()

        assert (app.provider_name, app.model) == ("ANTHROPIC", "claude-sonnet-5")


# ---------------------------------------------------------------------------
# ---- §21 batch 31: /window and /trigger -----------------------------------
# ---------------------------------------------------------------------------

def _capture(app) -> tuple:
    """(system lines, error lines) written by a command handler."""
    system, errors = [], []
    app._transcript.write_system = lambda text: system.append(str(text))
    app._transcript.write_error = lambda text: errors.append(str(text))
    return system, errors


class TestTheWindowAndTheTrigger:
    """Batch 31. /window and /trigger -- the two commands that decide
    when a turn is compacted, and what the figures behind them mean.
    """

    @pytest.mark.parametrize("text,expected", [
        ("40000", 40_000),
        ("40k", 40_000),
        ("40K", 40_000),
        ("1m", 1_000_000),
        ("1.5m", 1_500_000),
    ])
    def test_token_counts_parse(self, text, expected):
        from tui.app import _parse_token_count

        assert _parse_token_count(text) == (expected, None)


    @pytest.mark.parametrize("text", ["", "abc", "40kb", "-5", "0", "1e", "k"])
    def test_a_token_count_it_does_not_fully_understand_is_refused(self, text):
        """Rejected rather than salvaged. Reading `40kb` as 40k would set a
        number the user did not ask for and then report success."""
        from tui.app import _parse_token_count

        tokens, error = _parse_token_count(text)
        assert tokens is None and error


    @pytest.mark.asyncio
    async def test_trigger_sets_a_session_override_and_moves_the_threshold(self):
        from core import compaction, session
        from tui.app import _cmd_trigger

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        async with app.run_test() as pilot:
            system, errors = _capture(app)
            _cmd_trigger(app, "80k")
            await pilot.pause()

        assert not errors
        assert session.trigger_for("ANTHROPIC", "claude-sonnet-5") == 80_000
        _, compact_at = compaction.thresholds(
            "claude-sonnet-5", provider_name="ANTHROPIC")
        assert compact_at == 80_000
        assert any("this session only" in line for line in system)
        session.clear()


    @pytest.mark.asyncio
    async def test_a_trigger_below_its_dependent_floors_is_REFUSED(self):
        """Eagerly, against the same function the automatic path uses.

        Without this the value is accepted here and raises ValueError later
        inside should_compact() -- on the hot path, mid-turn, a long way from
        the command that caused it. The message must name the floor.
        """
        from core import session
        from tui.app import _cmd_trigger

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        async with app.run_test() as pilot:
            system, errors = _capture(app)
            _cmd_trigger(app, "5k")
            await pilot.pause()

        assert session.trigger_for("ANTHROPIC", "claude-sonnet-5") is None
        assert errors and "warning_margin" in errors[0]
        session.clear()


    @pytest.mark.asyncio
    async def test_lowering_the_trigger_under_the_thread_says_a_fold_is_coming(self):
        """The fold is legitimate and bounded -- compact() returns no-progress
        on every evaluation after the first -- but arriving unannounced would
        read as the command having done something it did not."""
        from core import session
        from tui.app import _cmd_trigger

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        async with app.run_test() as pilot:
            app._memory = SimpleNamespace(last_input_tokens=35_000)
            system, errors = _capture(app)
            _cmd_trigger(app, "20k")
            await pilot.pause()

        assert not errors
        assert any("expect one compaction" in line for line in system)
        session.clear()


    @pytest.mark.asyncio
    async def test_a_trigger_above_the_thread_says_nothing_about_folding(self):
        from core import session
        from tui.app import _cmd_trigger

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        async with app.run_test() as pilot:
            app._memory = SimpleNamespace(last_input_tokens=12_000)
            system, errors = _capture(app)
            _cmd_trigger(app, "80k")
            await pilot.pause()

        assert not any("expect one compaction" in line for line in system)
        session.clear()


    @pytest.mark.asyncio
    async def test_window_warns_but_does_not_refuse_above_the_reported_window(self):
        """Raising it is the best reason to have the command -- a gateway or a
        self-hosted endpoint can report its own default rather than the
        deployment's real window -- so refusing would block exactly the case
        it exists for."""
        from core import client as client_module
        from core import model_windows
        from tui.app import _cmd_window

        client_module._context_window_cache[("ANTHROPIC", "claude-sonnet-5")] = 200_000

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        async with app.run_test() as pilot:
            system, errors = _capture(app)
            _cmd_window(app, "1m")
            await pilot.pause()

        assert model_windows.window_for("ANTHROPIC", "claude-sonnet-5") \
            == 1_000_000
        assert errors and "200,000" in errors[0]
        client_module._context_window_cache.clear()


    @pytest.mark.asyncio
    async def test_a_window_at_or_below_the_backstop_margin_is_REFUSED(self):
        """compact_at would clamp to its floor of 1 and every evaluation of a
        research pass would compact."""
        from core import model_windows
        from tui.app import _cmd_window

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        async with app.run_test() as pilot:
            system, errors = _capture(app)
            _cmd_window(app, str(config.COMPACTION_PIPELINE_BACKSTOP_TOKENS))
            await pilot.pause()

        assert model_windows.window_for("ANTHROPIC", "claude-sonnet-5") is None
        assert errors and "backstop" in errors[0]


    @pytest.mark.asyncio
    async def test_a_remembered_window_is_confirmed_only_when_it_reached_disk(self,
            mocker):
        """/theme and /model's rule, applied to the third preference: a
        failure WARNS inside the store and reaches the transcript through
        TranscriptLogHandler, so the command must not also claim a save it did
        not make. The value is still reported; only the claim goes."""
        from tui.app import _cmd_window

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        async with app.run_test() as pilot:
            system, _ = _capture(app)
            _cmd_window(app, "400k")
            await pilot.pause()
            assert any("Remembered for this model" in line for line in system)

            mocker.patch("core.model_windows.remember_window", return_value=False)
            system2, _ = _capture(app)
            _cmd_window(app, "500k")
            await pilot.pause()

        assert any("Context window 500k" in line for line in system2), (
            "the number is still reported; only the claim that it was saved goes")
        assert not any("Remembered for this model" in line for line in system2)


    @pytest.mark.asyncio
    async def test_off_clears_the_remembered_window_and_leaves_the_trigger(self):
        from core import model_windows, session
        from tui.app import _cmd_window

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        async with app.run_test() as pilot:
            model_windows.remember_window("ANTHROPIC", "claude-sonnet-5", 400_000)
            session.set_trigger("ANTHROPIC", "claude-sonnet-5", 80_000)
            system, errors = _capture(app)
            _cmd_window(app, "off")
            await pilot.pause()

        assert model_windows.window_for("ANTHROPIC", "claude-sonnet-5") is None
        assert session.trigger_for("ANTHROPIC", "claude-sonnet-5") == 80_000
        assert any("cleared" in line for line in system)
        session.clear()


    @pytest.mark.asyncio
    async def test_the_bare_form_reports_the_value_and_its_provenance(self):
        """Provenance is the point: four sources can answer for the window, and
        a number with no source attached is what makes someone edit the wrong
        one."""
        from core import model_windows
        from tui.app import _cmd_window

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        async with app.run_test() as pilot:
            system, _ = _capture(app)
            _cmd_window(app, "")
            await pilot.pause()
            assert any("facts.yaml" in line for line in system)

            model_windows.remember_window("ANTHROPIC", "claude-sonnet-5", 400_000)
            system2, _ = _capture(app)
            _cmd_window(app, "")
            await pilot.pause()

        assert any("remembered for" in line and "400,000" in line
                   for line in system2)


    @pytest.mark.asyncio
    async def test_switching_model_clears_the_trigger_but_keeps_the_window(self, mocker):
        """Batch 44 split what §31 had joined.

        The trigger is cleared and SAID rather than dropped quietly -- a
        number tuned for one model must not govern the next. The remembered
        window is NOT cleared: it is a fact about a deployment, kept per pair,
        and a /model switch simply resolves a different key."""
        mocker.patch("credentials.load_provider_data", return_value=_TWO_PROVIDERS)
        from core import model_windows, session
        from tui.app import _cmd_model

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        async with app.run_test() as pilot:
            model_windows.remember_window("ANTHROPIC", "claude-sonnet-5", 400_000)
            session.set_trigger("ANTHROPIC", "claude-sonnet-5", 80_000)
            system, _ = _capture(app)
            _cmd_model(app, "OPENAI gpt-4o")
            await pilot.pause()

        assert session.state() == {}
        assert any("cleared by the switch" in line for line in system)

        # The window survives the round trip; the trigger does not.
        assert session.trigger_for("ANTHROPIC", "claude-sonnet-5") is None
        assert model_windows.window_for("ANTHROPIC", "claude-sonnet-5") == 400_000
        session.clear()


    @pytest.mark.asyncio
    async def test_switching_model_says_nothing_when_no_override_was_set(self, mocker):
        """A switch on a session that never touched these must not print a
        line about state it did not have."""
        mocker.patch("credentials.load_provider_data", return_value=_TWO_PROVIDERS)
        from tui.app import _cmd_model

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        async with app.run_test() as pilot:
            system, _ = _capture(app)
            _cmd_model(app, "OPENAI gpt-4o")
            await pilot.pause()

        assert not any("cleared by the switch" in line for line in system)


    @pytest.mark.asyncio
    async def test_setting_a_trigger_before_the_first_message_makes_no_thread(self):
        """Setting one before any message is half of what the command is for.

        `app.memory` is a property that CREATES and persists a
        ConversationThread row on first use, so reading it here would leave
        the phantom empty thread its own docstring describes having fixed --
        launch the TUI, type /trigger, quit, and the Ctrl+T picker fills with
        a row carrying nothing but an id.
        """
        from core import session
        from tui.app import _cmd_trigger

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        async with app.run_test() as pilot:
            assert app._memory is None
            system, errors = _capture(app)
            _cmd_trigger(app, "80k")
            await pilot.pause()

        assert not errors
        assert session.trigger_for("ANTHROPIC", "claude-sonnet-5") == 80_000
        assert app._memory is None, "the command created a thread"
        session.clear()


    def test_both_commands_are_registered(self):
        """/help is generated from the registry, so registration is what makes
        them discoverable at all."""
        from tui.commands import registry

        names = {c.name for c in registry.all()}
        assert {"window", "trigger"} <= names


    @pytest.mark.asyncio
    async def test_switching_model_revalidates_the_effort_level(self, mocker):
        """Effort is per-MODEL. A level the old model accepted can be rejected
        outright by the new one, and every later turn would fail with a
        provider 400 — the exact failure the mount-time check exists to stop,
        reachable again through a switch."""
        mocker.patch("credentials.load_provider_data", return_value=_TWO_PROVIDERS)
        mocker.patch("tui.app.api_initialization", return_value=object())
        # The NEW model exposes no effort control at all.
        mocker.patch("tui.app.effort_levels_for_model", return_value=[])

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {"tui": {"effort": "high"}})
        async with app.run_test() as pilot:
            app.effort = "high"          # survived mount validation in this fake
            app.query_one("#prompt").value = "/model OPENAI gpt-4o"
            await pilot.press("enter")
            assert await settle(pilot, lambda: app.effort is None), \
                "a stale effort level survived the model switch"


    @pytest.mark.asyncio
    async def test_the_header_shows_which_model_the_next_turn_uses(self, mocker):
        """The mount banner scrolls away, so after a switch nothing on screen
        said what the next turn would actually call."""
        mocker.patch("credentials.load_provider_data", return_value=_TWO_PROVIDERS)

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app.sub_title == "ANTHROPIC | claude-sonnet-5"

            app.query_one("#prompt").value = "/model OPENAI gpt-4o"
            await pilot.press("enter")
            await pilot.pause()
            assert app.sub_title == "OPENAI | gpt-4o"


    @pytest.mark.asyncio
    async def test_bare_model_reports_without_changing_anything(self, mocker):
        mocker.patch("credentials.load_provider_data", return_value=_TWO_PROVIDERS)
        written = []

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        async with app.run_test() as pilot:
            mocker.patch.object(type(app._transcript), "write_system",
                                side_effect=lambda self, t: written.append(t),
                                autospec=True)
            app.query_one("#prompt").value = "/model"
            await pilot.press("enter")
            await pilot.pause()

        assert (app.provider_name, app.model) == ("ANTHROPIC", "claude-sonnet-5")
        joined = " ".join(written)
        assert "ANTHROPIC" in joined and "claude-sonnet-5" in joined
        # Only providers that actually have a key -- listing LOCAL as ready
        # would send the user at a provider whose every call 401s.
        assert "LOCAL" not in joined.split("Providers with a key:")[1]


    @pytest.mark.asyncio
    async def test_the_new_model_reaches_the_next_model_call(self, _mocked_loop):
        """The switch has to TRAVEL: app -> _run -> call_model_stream. Asserted
        on the call arguments, because setting the attribute proves only that
        the attribute was set."""
        _mocked_loop.patch("credentials.load_provider_data",
                           return_value=_TWO_PROVIDERS)
        _mocked_loop.patch("core.loop.registry.approval_needed", return_value=False)
        stream = _mocked_loop.patch(
            "core.loop.call_model_stream",
            side_effect=make_stream_sequence(make_model_response(text="hi"),
                                             make_model_response(text="hello")),
        )

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "hello"
            await pilot.press("enter")
            assert await settle(pilot, lambda: stream.called and not app._busy)
            app.query_one("#prompt").value = "/model OPENAI gpt-4o"
            await pilot.press("enter")
            await pilot.pause()

            app.query_one("#prompt").value = "hello"
            await pilot.press("enter")
            assert await settle(pilot, lambda: stream.call_count == 2
                                and not app._busy)

        # call_model_stream(client, provider, model, messages, system, tools, ...)
        assert stream.call_args[0][1] == "OPENAI"
        assert stream.call_args[0][2] == "gpt-4o"
        assert "Your current model is claude-sonnet-5 from ANTHROPIC." in (
            stream.call_args_list[0][0][4])
        assert "Your current model is gpt-4o from OPENAI." in stream.call_args[0][4]
        assert "Your current model is claude-sonnet-5" not in stream.call_args[0][4]


# ---------------------------------------------------------------------------
# ---- Thread state and input handling (f43, f44, f45, r1-3) ---------------
# ---------------------------------------------------------------------------


class TestThreadStateAndInputHandling:
    """f43, f44, f45, r1-3. What a thread's state does to the input box."""

    @pytest.mark.asyncio
    async def test_launching_and_quitting_persists_no_thread(self, mocker):
        """Constructing a ConversationMemory persists a ConversationThread
        row, so building one at mount left a phantom empty thread behind
        every launch -- and the Ctrl+T picker filled with rows carrying only
        an id and a timestamp."""
        made = mocker.patch("tui.app.ConversationMemory")

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            made.assert_not_called()


    @pytest.mark.asyncio
    async def test_a_turn_still_creates_the_thread(self, _mocked_loop):
        """Control: deferring must not mean never."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            assert app._memory is None
            app.query_one("#prompt").value = "hello"
            await pilot.press("enter")
            await pilot.pause()
            assert app._memory is not None


    @pytest.mark.asyncio
    async def test_a_rejected_mid_turn_submission_is_not_discarded(self, _mocked_loop):
        """The input was cleared BEFORE the busy check, so a follow-up typed
        during a long turn (/research holds _busy for a whole ten-pass
        pipeline) was wiped and had to be retyped from memory."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app._busy = True
            app.query_one("#prompt").value = "my carefully typed follow-up"
            await pilot.press("enter")
            await pilot.pause()

            assert app.query_one("#prompt").value == "my carefully typed follow-up"


    @pytest.mark.asyncio
    async def test_new_thread_is_refused_mid_turn(self, _mocked_loop):
        """Swapping memory mid-turn leaves the worker running against the OLD
        one: its response persists into the abandoned thread while rendering
        under the new one."""
        from tui.app import _cmd_new

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "hello"
            await pilot.press("enter")
            await pilot.pause()
            before = app._memory

            app._busy = True
            _cmd_new(app, "")
            assert app._memory is before, "memory was swapped mid-turn"


    @pytest.mark.asyncio
    async def test_new_thread_clears_a_stale_goal_banner(self, _mocked_loop):
        """The banner is per-thread state, and /goal was the only path that
        refreshed it -- so after /new it kept showing the previous thread's
        objective, misrepresenting what governs the session."""
        from tui.app import _cmd_new
        from tui.widgets import GoalBanner

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.memory.set_extra("goal", "ship the review fixes")
            app.refresh_goal_banner()
            await pilot.pause()
            assert app.query_one("#goal-banner", GoalBanner).goal is not None

            _cmd_new(app, "")
            await pilot.pause()
            assert app.query_one("#goal-banner", GoalBanner).goal is None


    @pytest.mark.asyncio
    async def test_new_thread_redraws_the_window(self, _mocked_loop):
        """§43 (RM2). /new swapped the memory and wrote one line, so the
        previous conversation stayed on screen underneath it -- two threads
        concatenated, with only the second of them in context. The resume
        path had cleared the transcript since §27; this one had not."""
        from tui.app import _cmd_new

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "the previous conversation"
            await pilot.press("enter")
            await settle(pilot, lambda: not app._busy)
            assert any("the previous conversation" in text
                       for _role, text in app._transcript._entries)

            _cmd_new(app, "")
            await pilot.pause()

            assert not any("the previous conversation" in text
                           for _role, text in app._transcript._entries), \
                "the previous thread was still on screen after /new"
            assert app._transcript.as_text().strip().endswith(
                "Started a new thread.")


    @pytest.mark.asyncio
    async def test_new_thread_clears_the_state_that_answers_for_a_thread(self,
            _mocked_loop):
        """switch_to_thread's list, and switch_to_thread's reason: /claims
        reads these, so leaving them set makes the new thread answer with the
        old one's content. /copy last is on the list through the transcript
        reset, which has its own pin above."""
        from tui.app import _cmd_new

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app._last_run = object()
            app._live_claims = {"c1": {"tier": "HIGH"}}
            app._tool_names["call-1"] = "read"
            app._file_calls["call-1"] = ("write", {}, "")

            _cmd_new(app, "")
            await pilot.pause()

            assert app._last_run is None
            assert app._live_claims == {}
            assert app._tool_names == {}
            assert app._file_calls == {}


    @pytest.mark.asyncio
    async def test_the_redrawn_banner_reports_the_switched_model(self, _mocked_loop):
        """The banner is REPRINTED, not remembered from mount: a /model
        switch survives /new (it is session state), so a banner replaying
        the launch pair would name a model the next turn will not call."""
        from tui.app import _cmd_model, _cmd_new

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            _cmd_model(app, "ANTHROPIC switched-model")
            await pilot.pause()

            _cmd_new(app, "")
            await pilot.pause()

            assert app.model == "switched-model", "the switch did not survive /new"
            banner = (f"{app.provider_name} | {app.model} "
                      f"| theme {app._theme_name}")
            assert any(text == banner for _role, text in app._transcript._entries), \
                "the redrawn window never stated the pair the next turn will use"


    @pytest.mark.asyncio
    async def test_same_state_reassignment_does_not_redraw_the_raven(self):
        """always_update=True made watch_state fire on every same-value
        reassignment -- and every token_delta reassigns state to THINKING, so
        the watcher reset the frame, called Static.update() and re-paused the
        timer once per token for the whole stream. That is precisely the
        per-token redraw loop pause_animation exists to eliminate."""
        from tui import ravens
        from tui.widgets import RavenPanel

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            raven = app.query_one("#raven", RavenPanel)
            raven.state = ravens.THINKING
            await pilot.pause()

            # Pause the ANIMATION first. _render_state has two callers -- the
            # watcher and the 0.4s frame timer -- and only the watcher is under
            # test here. Counting both made this flaky rather than wrong: a
            # timer tick landing inside the measurement window shows up as a
            # redraw the reactive did not cause, which happens under full-suite
            # load and not when the file runs alone. This is also what the TUI
            # itself does while tokens stream, so it is not an artificial state.
            raven.pause_animation()

            # Count re-renders rather than watcher calls: _render_state is
            # what actually costs a redraw, and it is called by the watcher.
            calls = []
            original = raven._render_state
            raven._render_state = lambda: (calls.append(1), original())[1]

            for _ in range(20):            # 20 token deltas, same state
                raven.state = ravens.THINKING
            await pilot.pause()
            assert calls == [], f"{len(calls)} redraws for 20 identical deltas"

            raven.state = ravens.IDLE      # a genuine transition still fires
            await pilot.pause()
            assert calls, "a real state change stopped updating the raven"

    @pytest.mark.asyncio
    async def test_a_tick_released_by_a_resume_does_not_break_a_hold(
            self, monkeypatch):
        """Batch 200. Textual's timer task waits on an asyncio.Event
        while paused and resume() releases it: a pause_animation() before
        the task runs clears the event but cannot recall the release, so
        one tick ran inside the hold. The same race's idle half froze a
        hosted raven mid-blink (test_hosted_mode.py). The interval is
        shrunk so the hold always outlasts a tick."""
        from tui import ravens, widgets
        from tui.widgets import RavenPanel

        monkeypatch.setattr(widgets, "ANIMATION_INTERVAL", 0.001)
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            raven = app.query_one("#raven", RavenPanel)
            raven.state = ravens.THINKING
            assert await settle(pilot, lambda: raven._frame > 0)  # unheld
            raven.pause_animation()
            await asyncio.sleep(0.05)      # the timer parks, held
            frame = raven._frame
            raven.resume_animation()
            raven.pause_animation()        # taken back before the task runs
            await pump(pilot, 3)
            assert raven._frame == frame
            raven.resume_animation()       # a resume that stands animates
            assert await settle(pilot, lambda: raven._frame > frame)


    @pytest.mark.asyncio
    async def test_grill_me_runs_in_the_current_thread(self, mocker, tmp_path, fake_storage):
        """The locked §18 decision: /grill-me reads the LIVE history rather
        than a digest of it. That lives in run_one_shot, which passes
        self.memory.thread_id to continue_conversation -- so a version that
        spawned a fresh thread would grill an empty one.

        Driven through the real run_one_shot. test_agents' version stubs that
        method out, so it cannot see this at all.
        """
        from core import config_loader

        config_loader.initialize(str(tmp_path))
        continue_conv = mocker.patch(
            "core.loop.RunAgentLoop.continue_conversation",
            return_value=make_model_response(text="grilled"))

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            expected = app.memory.thread_id
            app.query_one("#prompt").value = "/grill-me"
            await pilot.press("enter")

            assert await settle(pilot, lambda: continue_conv.called), \
                "/grill-me never ran"

        assert continue_conv.call_args.kwargs["thread_id"] == expected
        assert "Your current model is test-model from ANTHROPIC." in (
            continue_conv.call_args.kwargs["system_prompt"])


    @pytest.mark.asyncio
    async def test_a_one_shot_surfaces_the_notices_its_turn_raised(self,
            mocker, tmp_path, fake_storage):
        """#172. continue_conversation drains _run() through
        run_to_completion(), which discards every non-final event -- so a
        compaction firing at the one-shot's boundary used to reach NEITHER
        route: no event, and a response.notices field nothing read. §21's
        "no silent compaction, ever" failed on exactly the command whose
        subject is the state of the thread.

        The fix carries response.notices on OneShotFinished and renders them
        through the SAME branch on_loop_event_message uses. Asserted on the
        transcript, not on a call count -- the failure this guards against is
        a display failure."""
        from core import config_loader

        config_loader.initialize(str(tmp_path))
        noticed = make_model_response(text="grilled")
        noticed.notices = [{"kind": "compaction",
                            "text": "12 earlier messages compacted into a summary"}]
        mocker.patch("core.loop.RunAgentLoop.continue_conversation",
                     return_value=noticed)

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "/grill-me"
            await pilot.press("enter")

            assert await settle(pilot, lambda: app._transcript.last_answer() == "grilled"), \
                "the one-shot never finished"

            rendered = [txt for _role, txt in app._transcript._entries
                        if "12 earlier" in txt]
            assert rendered, (
                "a compaction during /grill-me was silent -- #172's defect")


    @pytest.mark.asyncio
    async def test_the_one_shot_sees_the_thread_state_the_streaming_turn_sees(self,
            mocker, tmp_path, fake_storage):
        """#109. run_agent_turn applies goal, references and the checklist to
        every streaming turn; run_one_shot applied none of them -- so the one
        command whose subject is "what is still open" was the one run that
        could not see the open items, which live in memory.extra rather than
        in the message history a one-shot reads.

        Asserted on the prompt continue_conversation receives: that string is
        what the model is actually told, which is exactly what #109 got
        wrong. The goal banner being on screen above the grill answer is not
        the model knowing the goal.
        """
        from core import config_loader
        from core.loop import attach_ref
        from core.memory import ConversationMemory

        config_loader.initialize(str(tmp_path))
        continue_conv = mocker.patch(
            "core.loop.RunAgentLoop.continue_conversation",
            return_value=make_model_response(text="grilled"))

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            memory = app.memory
            # extra is a SNAPSHOT (core/memory.py); set_extra is the
            # write-through path, exactly what /goal and todo_write use.
            memory.set_extra("goal", "ship the batch")
            memory.set_extra("todos", [
                {"content": "pick a storage format", "status": "pending"}])
            source = ConversationMemory()
            source.add_user_message("the question about retries")
            attach_ref(memory, source.thread_id,
                       "a distilled summary of the retry question",
                       "first question about retries")

            app.query_one("#prompt").value = "/grill-me"
            await pilot.press("enter")
            assert await settle(pilot, lambda: continue_conv.called), \
                "/grill-me never ran"

        prompt = continue_conv.call_args.kwargs["system_prompt"]
        assert "ship the batch" in prompt, \
            "the one-shot ran without the thread's goal"
        assert "pick a storage format" in prompt, \
            "the one-shot ran without the checklist"
        assert "### first question about retries" in prompt, \
            "the one-shot ran without its references"


    @pytest.mark.asyncio
    async def test_the_one_shot_never_adds_the_memories_tier(self,
            mocker, tmp_path, fake_storage):
        """#109's guard rail. The one-shot prompt comes from
        system_prompt_for(agent), which has already appended this agent's
        memories (M13) -- so run_one_shot must not call with_memories at all.
        A streaming turn guards the same call behind `active_agent is None`;
        here there is no condition to hide behind, because EVERY one-shot
        prompt was assembled through system_prompt_for."""
        from core import config_loader

        config_loader.initialize(str(tmp_path))
        mocker.patch("core.loop.RunAgentLoop.continue_conversation",
                     return_value=make_model_response(text="grilled"))
        import core.loop as core_loop
        mem_calls = []
        real_with_memories = core_loop.with_memories

        def _spy(prompt, *args, **kwargs):
            mem_calls.append(1)
            return real_with_memories(prompt, *args, **kwargs)

        mocker.patch("core.loop.with_memories", side_effect=_spy)

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "/grill-me"
            await pilot.press("enter")
            assert await settle(pilot, lambda: app._transcript.last_answer() == "grilled"), \
                "/grill-me never ran"

        assert not mem_calls, \
            "with_memories fired on a one-shot turn -- M13 duplication"


# ===========================================================================
# ---- #105: quitting while a research run is going --------------------------
# ===========================================================================
#
# Textual runs thread workers on non-daemon executor threads, so App.run()
# cannot return until the worker does -- and a /research worker is a
# ten-pass pipeline. exit() already set _shutting_down; what was missing is
# anything READING it on the forwarding path, so quitting waited for the
# pipeline with no UI. The fix makes _forwarding stop at its next event and
# close the generator -- §22's abandoned run, honestly neither complete nor
# failed.

class _ClosableEvents:
    """An events iterable that records close(), like a generator would."""

    def __init__(self, events):
        self._it = iter(events)
        self.closed = False

    def __iter__(self):
        return self

    def __next__(self):
        return next(self._it)

    def close(self):
        self.closed = True


class TestQuittingWhileAResearchRunIsGoing:
    """#105. The forwarding loop stops at the next event once the shell
    is shutting down, rather than draining into a dead stack.
    """

    def test_forwarding_stops_at_the_next_event_when_shutting_down(self):
        """_forwarding is the consumer §22's abandonment semantics were
        written for: stopping early leaves the record 'running' with its
        checkpoints -- provided the underlying generator is actually closed,
        deterministically, here rather than at GC's leisure."""
        from types import SimpleNamespace

        from core.reasoning.events import PipelineEvent
        from tui.app import _forwarding

        def ev(kind):
            return PipelineEvent(kind=kind)

        app = SimpleNamespace(_shutting_down=False, post_message=lambda m: None)
        events = _ClosableEvents([ev("pass_start"), ev("trace_line"),
                                  ev("pass_complete")])
        outcome = {}

        got = list(_forwarding(app, events, outcome))
        assert [e.kind for e in got] == ["pass_start", "trace_line",
                                         "pass_complete"]
        assert not outcome.get("abandoned"), "a full drain read as abandoned"
        assert not events.closed

        # Flip mid-run: nothing further is forwarded, the source IS closed,
        # and work() can tell this apart from a bug.
        app._shutting_down = True
        events2 = _ClosableEvents([ev("pass_start"), ev("trace_line")])
        outcome2 = {}
        got2 = list(_forwarding(app, events2, outcome2))
        assert got2 == [], "events kept flowing after quit"
        assert outcome2.get("abandoned") is True
        assert events2.closed, "the pipeline generator was left to the GC"


    @pytest.mark.asyncio
    async def test_quitting_mid_run_abandons_it_without_calling_it_a_failure(self,
            mocker):
        """/quit during a ten-pass run must release the terminal within an
        event of the quit, skip artifacts (there is no finished run), and say
        what happened -- NOT print '[pipeline failed]'. The flag is set by
        hand here because THIS property is about the forwarding path reading
        it; that exit() arms it is pinned in test_review.py's r1-1 rewrite."""
        from core.reasoning.events import PipelineEvent

        def fake_stream(**kw):
            def gen():
                yield PipelineEvent(kind="pass_start", pass_id="Pass 1")
                for i in range(5000):
                    # A pass takes minutes; a trace line takes ~20ms. The
                    # pacing is what makes "quit mid-run" reachable at all --
                    # unpaced, the whole fake drains before the flag lands.
                    # Safe against close(): the generator executes on the
                    # WORKER's thread (the consumer drives next()), so close()
                    # always lands while it is suspended at this yield.
                    time.sleep(0.02)
                    yield PipelineEvent(kind="trace_line",
                                        text=f"working {i}")
                # No run_complete: a real quit lands mid-run.
            return gen()

        mocker.patch(
            "core.reasoning.orchestrator.stream_deep_research_pipeline",
            side_effect=fake_stream)
        mocker.patch("core.reasoning.output_writer.write_run_artifacts",
                     side_effect=AssertionError(
                         "an abandoned run must not write artifacts"))

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            from tui.app import _cmd_research
            _cmd_research(app, "what is entropy")
            assert await settle(pilot, lambda: app._busy), \
                "the run never started"

            app._shutting_down = True   # what exit() sets; arming pinned elsewhere
            assert await settle(pilot, lambda: not app._busy, timeout=10), \
                "quit did not release the worker within an event"
            await pump(pilot, 3)

            text = app._transcript.as_text()
            assert "abandoned" in text, \
                "the abandoned run went unexplained"
            assert "pipeline failed" not in text, \
                "the user's own quit was reported as a failure"


    @pytest.mark.asyncio
    async def test_quitting_while_busy_says_what_happens_to_the_work(self, _mocked_loop):
        """D4: with a turn running, every exit route says so instead of the
        window just ending. And when idle, nothing is announced."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app._busy = True
            app.exit()
            await pilot.pause()

            busy_lines = app._transcript.as_text()
            assert "quitting" in busy_lines, \
                "exit said nothing about the work it abandons"

        idle_app = VenastineApp("ANTHROPIC", "test-model", {})
        async with idle_app.run_test() as pilot:
            idle_app.exit()
            await pilot.pause()

            idle_lines = idle_app._transcript.as_text()
            assert "quitting" not in idle_lines, \
                "an idle exit announced an abandonment that never happened"


# ===========================================================================
# ---- #110: coverage for properties tui/app.py's own comments call out -----
# ===========================================================================
#
# Twelve mutations survived every file that touches this module. No defect
# is claimed here; each test below pins a property the production code's
# own comments identify as load-bearing, where the wrong edit currently
# looks right. Group numbers match the issue.


class TestAnActiveAgentStillGetsItsTiers:
    """#110. An active agent is given the thread-state tiers, and is
    given its memories once rather than twice.

    The spies sit on core.loop since batch 227: core.loop.session_tiers
    appends every tier, for this turn and the one-shot alike (A80).
    """

    @pytest.mark.asyncio
    async def test_an_active_agent_still_gets_the_thread_state_tiers(self,
            _mocked_loop, mocker):
        """#110 group 1. run_agent_turn applies refs and todos UNCONDITIONALLY
        -- M19's rule, whose own comment says the wrong edit looks right.
        Guarding either behind `active_agent is None` would make an active
        agent lose its thread state, and until now nothing went red."""
        import core.loop as core_loop
        from core.config_loader import AgentDef

        counts = {"refs": 0, "todos": 0}

        def _spy(name):
            real = getattr(core_loop, name)

            def wrapper(prompt, *a, **kw):
                counts[name[5:]] += 1
                return real(prompt, *a, **kw)

            return wrapper

        mocker.patch("core.loop.with_refs", side_effect=_spy("with_refs"))
        mocker.patch("core.loop.with_todos", side_effect=_spy("with_todos"))

        agent = AgentDef(
            name="sec", description="d", model="agent-model", provider="OPENAI",
            allowed_tools=None, approval_overrides={},
            use_project_context=False, use_memory=False, max_steps=None,
            body="BODY", tier="harness", path="/sec.md")

        stream = mocker.patch("core.loop.call_model_stream", side_effect=
                              make_stream_sequence(make_model_response(text="ok")))
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.active_agent = agent
            app.memory.set_extra("goal", "ship it")
            type_into_prompt(app, "hello")
            await pilot.press("enter")
            assert await settle(pilot, lambda: not app._busy), \
                "the turn never finished"

        assert counts["refs"] >= 1, \
            "an active agent lost its references (M19)"
        assert counts["todos"] >= 1, \
            "an active agent lost its checklist"
        assert stream.call_args[0][1:3] == ("OPENAI", "agent-model")
        prompt = stream.call_args[0][4]
        assert "BODY" in prompt
        assert prompt.count("Your current model is agent-model from OPENAI.") == 1
        assert "Your current model is test-model" not in prompt


    @pytest.mark.asyncio
    async def test_an_active_agent_is_not_given_its_memories_twice(self,
            _mocked_loop, mocker):
        """#110 group 1, M13's direction. An active agent gets its memories
        INSIDE system_prompt_for(); appending them again in run_agent_turn
        would duplicate the tier on every agent turn."""
        import core.loop as core_loop
        from core.config_loader import AgentDef

        mem_calls = []
        real_with_memories = core_loop.with_memories

        def _spy(prompt, *a, **kw):
            mem_calls.append(1)
            return real_with_memories(prompt, *a, **kw)

        mocker.patch("core.loop.with_memories", side_effect=_spy)

        agent = AgentDef(
            name="sec", description="d", model=None, provider=None,
            allowed_tools=None, approval_overrides={},
            use_project_context=False, use_memory=True, max_steps=None,
            body="BODY", tier="harness", path="/sec.md")

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.active_agent = agent
            type_into_prompt(app, "hello")
            await pilot.press("enter")
            assert await settle(pilot, lambda: not app._busy)

        assert mem_calls == [], \
            "with_memories fired behind an active agent -- duplicated tier"


def type_into_prompt(app, text):
    app.query_one("#prompt").value = text


class TestTheFailuresThatMustStayContained:
    """#110 group 2. Each of these is a failure that has to be reported
    without taking the turn, the panel or the shell down with it.
    """

    @pytest.mark.asyncio
    async def test_ctrl_t_is_refused_mid_turn(self, fake_storage):
        """#110 group 2. Swapping memory mid-turn leaves the worker writing
        into the abandoned thread while rendering under the new one; /model
        and /new have their guards pinned and ctrl+t did not."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            before = app.memory
            app._busy = True
            app.action_pick_thread()
            await pump(pilot, 3)

            assert app.memory is before, "memory was swapped mid-turn"
            assert not isinstance(app.screen, ThreadPickerScreen), \
                "the picker opened over a running turn"
            assert any("Still working" in t for _r, t in
                       app._transcript._entries)


    @pytest.mark.asyncio
    async def test_resuming_refreshes_the_todo_panel(self, fake_storage, mocker):
        """#110 group 2. §23 added this call for §27's reason ("a resume
        showed the previous thread's list"); deleting it was green because
        the test covered the callback and stopped one line short."""

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            spy = mocker.spy(app, "refresh_todo_panel")
            # A REAL thread: an unknown id would stop at the load guard
            # (#104) and never reach the refresh at all.
            app.switch_to_thread(app.memory.thread_id)
            await pump(pilot, 3)
            assert not [t for _r, t in app._transcript._entries
                        if "Could not open" in t], "the resume never happened"

        assert spy.called, "a resume kept the previous thread's checklist"


    def test_a_worker_error_is_reported_not_swallowed(self, mocker):
        """/#110 group 3, AC3's second half. exit_on_error=False keeps the
        app alive through a worker exception; on_worker_state_changed is what
        makes that exception VISIBLE. Neutering the body was green."""
        from textual.worker import WorkerState

        app = VenastineApp("ANTHROPIC", "test-model", {})
        seen = []
        mocker.patch.object(app, "notify",
                            side_effect=lambda *a, **k: seen.append(a))
        # `name` because the handler logs WHICH worker died (batch 78), and a
        # double missing it fails inside the handler rather than at the
        # assertion -- which is how it read as a textual problem when it was
        # not one. The four names run_worker uses are "turn", "one-shot",
        # "research" and "compact".
        event = SimpleNamespace(worker=SimpleNamespace(
            name="turn", state=WorkerState.ERROR,
            error=RuntimeError("boom")))
        app.on_worker_state_changed(event)

        assert seen, "the worker's exception was reported nowhere"
        assert "boom" in str(seen[0])


    @pytest.mark.asyncio
    async def test_an_unknown_copy_target_is_an_error_not_everything(self):
        """#110 group 4. The unknown-OPTION check is pinned beside this; the
        unknown-TARGET check is its twin. `_parse_copy_args` rejecting is what
        stops `/copy repot` from silently falling through to the whole
        session."""
        from tui.app import _cmd_copy

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            sent = []
            app.copy_to_clipboard = lambda text: sent.append(text)
            _cmd_copy(app, "repot")
            await pump(pilot, 3)

            assert any("Unknown copy target" in t for _r, t in
                       app._transcript._entries), "the typo passed silently"
            assert sent == [], "/copy repot copied SOMETHING"


    @pytest.mark.asyncio
    async def test_a_malformed_claims_id_is_contained(self, fake_storage):
        """#110 group 4. Narrowing `_stored_claims`' except ValueError was
        green: a malformed id reaching the message pump would take the app
        down from a read-only command (#104's shape, one command along)."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.show_claims("not-a-uuid")
            await pump(pilot, 3)

            assert any(t.startswith("/claims:") for _r, t in
                       app._transcript._entries), "the failure was silent"
            assert app.is_running, \
                "the malformed id reached the message pump and took the app down"


    @pytest.mark.asyncio
    async def test_the_tier_tally_keys_by_claim_id_not_by_event(self, mocker):
        """#110 group 4, the app-side seam. The widget keys by claim id and
        that IS pinned; this pins the handler FEEDING it the claim id. A
        fresh id per event is exactly §26's stated failure -- 6c re-tiers the
        same claim once per retry round, so counting reports more claims than
        the run has and the number keeps climbing."""
        from core.reasoning.events import PipelineEvent
        from tui.app import PipelineEventMessage
        from tui.widgets import ResearchProgress

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            panel = app.query_one(ResearchProgress)

            def tiered(cid, tier):
                return PipelineEventMessage(PipelineEvent(
                    kind="claim_tiered", claim_id=cid, tier=tier))

            app.post_message(tiered("c1", "HIGH"))
            await pump(pilot, 3)
            app.post_message(tiered("c2", "HIGH"))
            await pump(pilot, 3)
            app.post_message(tiered("c1", "LOW"))   # 6c re-tiers it
            await pump(pilot, 3)

        assert set(panel._tiers) == {"c1", "c2"}, (
            f"the tally counted events, not claims: {panel._tiers}")
        assert panel._tiers["c1"] == "LOW", "a re-tier did not land"


    @pytest.mark.asyncio
    async def test_the_one_shot_answer_reloads_the_live_memory(self,
            mocker, tmp_path, fake_storage):
        """#110 group 4. on_one_shot_finished's docstring promises the reload
        ("so the next streaming turn sees it too"); deleting it was green."""
        from core import config_loader

        config_loader.initialize(str(tmp_path))
        mocker.patch("core.loop.RunAgentLoop.continue_conversation",
                     return_value=make_model_response(text="grilled"))

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            before = app.memory
            app.query_one("#prompt").value = "/grill-me"
            await pilot.press("enter")
            assert await settle(pilot,
                                lambda: app._transcript.last_answer() == "grilled")

            assert app.memory is not before, "the live memory was never reloaded"
            assert app.memory.thread_id == before.thread_id


    @pytest.mark.asyncio
    async def test_a_failed_artifact_write_does_not_advertise_the_review_record(self,
            fake_storage):
        """#110 group 4, r4-3's transport. ResearchFinished carries
        artifacts_ok so the summary cannot point at a 07_review.json that was
        never written; posting without the flag was green."""
        from core.reasoning.base import PipelineRun
        from tui.app import ResearchFinished

        def run_with_review():
            run = PipelineRun(user_query="q")
            run.final_report = "report"
            run.subagent_reviews = [{"decision": "accept"}]
            return run

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.on_research_finished(
                ResearchFinished(run_with_review(), None, artifacts_ok=False))
            await pump(pilot, 3)
            failed_text = app._transcript.as_text()

            app.on_research_finished(
                ResearchFinished(run_with_review(), None, artifacts_ok=True))
            await pump(pilot, 3)
            ok_text = app._transcript.as_text()

            assert "artifact write FAILED" in failed_text
            assert "full record in 07_review.json" not in failed_text, (
                "the summary pointed at a review record that was never written")
            assert "no 07_review.json" in failed_text
            assert "full record in 07_review.json" in ok_text


# ===========================================================================
# ---- #104: a storage failure must not take the shell down ------------------
# ===========================================================================
#
# §27 gave both shells ONE replay function and one rule about what a failure
# there means. main.py implements it -- `main._print_replay` has a documented
# `except Exception`, and unit 13's mutation batch pins it (M21). tui/app.py
# did not, and it is the shell where the consequence is losing the session
# rather than losing a screenful.
#
# Every call below runs on the UI THREAD, inside a screen-dismiss callback or
# a message handler, so an uncaught exception does not fail the command -- it
# reaches Textual's message pump and tears the app down.
#
# Not hypothetical: app.db is one SQLite file and nothing stops a CLI research
# run and a TUI session sharing it, so `database is locked` on a read needs
# nothing to be wrong with the data. `storage._to_neutral` also calls
# json.loads unguarded, while its sibling `_first_user_messages` guards the
# identical call -- so the picker's PREVIEW is safe while selecting the row it
# previewed was not.
#
# The assertion is `app.is_running`, not "an error was shown". A test that
# only checked the message passes against a version that reports the failure
# and then dies.

from datetime import datetime
from uuid import uuid4

from tui.screens import ThreadPickerScreen


def _one_thread(thread_id):
    return [{"id": str(thread_id), "created_at": datetime(2026, 1, 1, 12, 0),
             "preview": "hello"}]


async def _open_picker_and_choose(pilot, app, thread_id):
    app.action_pick_thread()
    assert await settle(pilot, lambda: isinstance(app.screen,
                                                  ThreadPickerScreen)), \
        "the picker never opened"
    app.screen.dismiss(thread_id)
    await settle(pilot, lambda: not isinstance(app.screen,
                                               ThreadPickerScreen))


class TestAStorageFailureDoesNotTakeTheShellDown:
    """#104. Storage is allowed to fail; the shell is not."""

    @pytest.mark.asyncio
    async def test_a_replay_failure_while_resuming_does_not_kill_the_tui(self, mocker):
        """The CLI's `test_a_replay_failure_does_not_stop_the_session`, in the
        other shell. The thread is loaded and usable whether or not it can be
        drawn.

        The old sequence was: clear the transcript, write "Resumed thread
        <uuid>.", then die -- so the user was left with a torn-down TUI and the
        thread they picked still in the picker next launch.
        """
        thread_id = uuid4()
        mocker.patch("tui.app.storage.list_threads",
                     return_value=_one_thread(thread_id))
        mocker.patch("tui.app.ConversationMemory")
        mocker.patch("tui.app.replay_entries",
                     side_effect=RuntimeError("archive read failed"))

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await _open_picker_and_choose(pilot, app, thread_id)
            running = app.is_running

        assert running, "a replay failure took the whole app down"


    @pytest.mark.asyncio
    async def test_a_replay_failure_still_leaves_the_thread_switched(self, mocker):
        """Contained, not swallowed: the failure is a DISPLAY failure, so the
        resume itself must still have happened. A guard that also skipped the
        memory swap would pass the test above while quietly making resume a
        no-op."""
        thread_id = uuid4()
        mocker.patch("tui.app.storage.list_threads",
                     return_value=_one_thread(thread_id))
        memory = mocker.patch("tui.app.ConversationMemory")
        mocker.patch("tui.app.replay_entries",
                     side_effect=RuntimeError("archive read failed"))

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await _open_picker_and_choose(pilot, app, thread_id)
            switched = app._memory is memory.return_value

        assert switched, "the thread was not opened at all"


    @pytest.mark.asyncio
    async def test_a_failure_opening_the_thread_leaves_the_session_on_the_old_one(self,
            mocker):
        """The other half, and the reason the two reads are ordered as they
        are. If the thread cannot be LOADED there is nothing to switch to, so
        the switch must not happen -- which is only true while that read stays
        above the transcript reset.
        """
        thread_id = uuid4()
        mocker.patch("tui.app.storage.list_threads",
                     return_value=_one_thread(thread_id))
        mocker.patch("tui.app.ConversationMemory",
                     side_effect=RuntimeError("database is locked"))

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            before = app._memory
            await _open_picker_and_choose(pilot, app, thread_id)
            running, after = app.is_running, app._memory

        assert running, "a failed thread open took the whole app down"
        assert after is before, "the session switched to a thread it could not open"


    @pytest.mark.asyncio
    async def test_a_failure_listing_threads_does_not_kill_the_tui(self, mocker):
        """Before the picker even opens, and on the UI thread."""
        mocker.patch("tui.app.storage.list_threads",
                     side_effect=RuntimeError("database is locked"))

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.action_pick_thread()
            await pump(pilot, 3)
            running, screen = app.is_running, app.screen

        assert running, "a failed thread listing took the whole app down"
        assert not isinstance(screen, ThreadPickerScreen), \
            "a picker opened over a listing that failed"


    @pytest.mark.asyncio
    async def test_a_storage_failure_in_the_claims_view_does_not_kill_the_tui(self,
            mocker):
        """`_stored_claims` caught ValueError only -- a malformed uuid or an
        unknown run -- so a STORAGE-level failure reached the message pump from
        a read-only command whose worst honest outcome is "I could not show you
        that run".
        """
        mocker.patch("core.reasoning.pipeline_storage.load_pipeline_run",
                     side_effect=RuntimeError("database is locked"))

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.show_claims(str(uuid4()))
            await pump(pilot, 3)
            running = app.is_running

        assert running, "a storage failure in /claims took the whole app down"


    @pytest.mark.asyncio
    async def test_a_storage_failure_starting_a_turn_does_not_kill_the_tui(self, mocker):
        """The FIRST touch of `self.memory` on the UI thread, which is also
        where the lazy ConversationMemory() is constructed and its thread row
        written.

        Asserts `_busy` was released as well: it is set before this read, and
        leaving it True wedges the shell into refusing every later turn with
        "Still working" for a turn that never started.
        """
        mocker.patch("tui.app.ConversationMemory",
                     side_effect=RuntimeError("database is locked"))

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "hello"
            await pilot.press("enter")
            await pump(pilot, 3)
            running, busy = app.is_running, app._busy

        assert running, "a storage failure starting a turn took the whole app down"
        assert not busy, "the shell was left refusing every later turn"


# ---------------------------------------------------------------------------
# ---- /resume <thread-id> (#30/#32 owner follow-up) --------------------------
# ---------------------------------------------------------------------------


class TestResumingAThreadById:
    """#30/#32 owner follow-up. /resume <thread-id>."""

    @pytest.mark.asyncio
    async def test_resume_command_opens_a_thread_by_id(self, mocker):
        """The by-id path the capped picker leans on. Asserted on the memory
        swap and the transcript, not on any widget -- same reasoning as AC2:
        what matters is that the thread actually opened."""
        from tui.app import _cmd_resume

        thread_id = uuid4()
        memory = mocker.patch("tui.app.ConversationMemory")
        mocker.patch("tui.app.replay_entries", return_value=[])

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await settle(pilot, lambda: app.is_running)
            _cmd_resume(app, str(thread_id))
            assert await settle(
                pilot, lambda: app._memory is memory.return_value), \
                "/resume did not open the thread"

        kwargs = memory.call_args.kwargs
        assert kwargs.get("thread_id") == thread_id


    @pytest.mark.asyncio
    async def test_resume_with_a_malformed_id_says_so_and_switches_nothing(self, mocker):
        """A typo must not be silently swallowed into a chat turn (the
        command registry already refuses unknown names); it names the problem
        and leaves the session exactly where it was."""
        from tui.app import _cmd_resume

        mocker.patch("tui.app.ConversationMemory")
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await settle(pilot, lambda: app.is_running)
            before = app._memory
            _cmd_resume(app, "not-a-uuid")
            await pump(pilot, 3)

        assert app._memory is before


    @pytest.mark.asyncio
    async def test_resume_with_no_argument_shows_usage(self, mocker):
        from tui.app import _cmd_resume

        mocker.patch("tui.app.ConversationMemory")
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await settle(pilot, lambda: app.is_running)
            _cmd_resume(app, "")
            await pump(pilot, 3)
            text = app._transcript.as_text()
        assert "/resume" in text


    @pytest.mark.asyncio
    async def test_an_unknown_thread_id_reports_and_stays_put(self, mocker):
        """storage raises ValueError for an unknown id; switch_to_thread
        contains it. /resume inherits both behaviours by construction -- this
        test exists so that stays true even if someone re-derives the path."""
        from tui.app import _cmd_resume

        thread_id = uuid4()
        mocker.patch("tui.app.ConversationMemory",
                     side_effect=ValueError("No conversation thread found"))
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await settle(pilot, lambda: app.is_running)
            _cmd_resume(app, str(thread_id))
            await settle(pilot, lambda: "Could not open thread" in
                         (app._transcript.as_text() or ""))


    def test_the_resume_command_is_registered(self):
        import tui.commands as commands_module
        from tui.app import register_builtin_commands

        register_builtin_commands()
        command = commands_module.registry.get("resume")
        assert command is not None
        assert command.usage == "<thread-id>"


# ---------------------------------------------------------------------------
# ---- #107: one timeout callback, both branches, truthful per kind ---------
# ---------------------------------------------------------------------------

class _Rec:
    def __init__(self):
        self.lines = []

    def write_system(self, t):
        self.lines.append(t)


class _Screen:
    def __init__(self):
        self.dismissed = None

    def dismiss(self, value):
        self.dismissed = value


def _timeout_app():
    """The same bare-instance seam test_review's f15 pin uses: the
    callback logic is pure -- read the stack, maybe dismiss, write a
    line -- so it needs no pilot."""
    from tui.app import VenastineApp

    class _Bare(VenastineApp):
        @property
        def _transcript(self):
            return self._t

        @property
        def screen_stack(self):
            return self._stack

    app = _Bare.__new__(_Bare)
    app._t = _Rec()
    app._stack = []
    return app


PERMISSION = dict(
    dismiss_with=False,
    on_timeout_line="[no answer for shell — denied; the run continues]",
    after_line=("[answer arrived after the timeout — that call was "
                "denied; the run continues]"))
SIGNOFF = dict(
    dismiss_with=False,
    on_timeout_line=(
        "[no answer for researcher (subagent sign-off) — denied; "
        "the spawn was refused]"),
    after_line="[answer arrived after the timeout — the spawn was refused]")
CONFIRM = dict(
    dismiss_with=False,
    on_timeout_line="[no answer — nothing was written]",
    after_line="[answer arrived after the timeout — nothing was written]")
QUESTION = dict(
    dismiss_with=False,
    on_timeout_line="[no answer — the model was told nobody answered]",
    after_line=("[answer arrived after the timeout — the model was told "
                "nobody answered]"))


class TestOneTimeoutCallbackBothBranches:
    """#107. One callback, two branches, and a line that is truthful
    about which of them happened.
    """

    @pytest.mark.parametrize("kind", [PERMISSION, SIGNOFF, CONFIRM, QUESTION])
    def test_a_timeout_dismisses_and_says_what_happened(self, kind):
        """Every kind keeps its raw dismissal value and gets ONE truthful
        'no answer' sentence (#107)."""
        app = _timeout_app()
        screen = _Screen()
        app._stack = [screen]

        app._timed_out_ask(screen, **kind)

        assert screen.dismissed == kind["dismiss_with"]
        assert any(kind["on_timeout_line"] in line
                   for line in app._transcript.lines), (
            "the no-answer line must name what actually happened")


    @pytest.mark.parametrize("kind", [PERMISSION, SIGNOFF, CONFIRM, QUESTION])
    def test_an_answer_landing_after_the_timeout_is_acknowledged(self, kind):
        """The review callback has handled this race since §20; the other
        kinds said either the wrong thing or nothing. All of them now say
        the answer went nowhere, without re-dismissing (#107)."""
        app = _timeout_app()
        screen = _Screen()
        app._stack = []                # they clicked between get() and here

        app._timed_out_ask(screen, **kind)

        assert screen.dismissed is None, (
            "a screen the user already dismissed must not be dismissed again")
        assert any(kind["after_line"] in line
                   for line in app._transcript.lines), (
            "silence sends them to the summary to work out that their "
            "click did nothing")
        assert not any("no answer" in line for line in app._transcript.lines)


    def test_the_question_timeout_does_not_claim_nothing_was_written(self):
        """The old confirm sentence was written for /init and inherited by
        ask_user, where nothing is ever proposed to be written -- the model
        is told nobody answered, and the line should say so (#107)."""
        app = _timeout_app()
        screen = _Screen()
        app._stack = [screen]

        app._timed_out_ask(screen, **QUESTION)

        lines = "\n".join(app._transcript.lines)
        assert "nobody answered" in lines
        assert "nothing was written" not in lines


    def test_after_a_quit_the_timeout_narration_stays_silent(self):
        """#105's family. exit() releases the channel with a value, so a
        timeout callback landing after it describes an app that no longer
        exists -- and writes to widgets that may already be gone. The flag
        that stops _forwarding silences this narration too."""
        app = _timeout_app()
        screen = _Screen()
        app._stack = [screen]
        app._shutting_down = True          # what exit() sets before releasing

        app._timed_out_ask(screen, **PERMISSION)

        assert screen.dismissed is None, \
            "a post-quit timeout must not dismiss into a dead stack"
        assert app._transcript.lines == [], \
            "the shutdown narration must stay silent after a quit"

REVIEW = dict(
    dismiss_with=("reject", ""),
    on_timeout_line="[no answer — correction rejected; the review continues]",
    after_line=("[answer arrived after the timeout — that correction was "
                "already rejected; the review continues]"))

ASKS = [
    ("permission",
     lambda app: app.ask_permission_blocking("shell", {"query": "x"}, None),
     PERMISSION),
    ("signoff",
     lambda app: app.ask_signoff_blocking("researcher", ["web_search"]),
     SIGNOFF),
    ("confirm",
     lambda app: app.ask_confirm_blocking("Title", "Body"), CONFIRM),
    ("choice", lambda app: app.ask_choice_blocking({}), CONFIRM),
    ("question",
     lambda app: app.ask_question_blocking({"question": "Which database?"}),
     QUESTION),
    ("review",
     lambda app: app.ask_review_blocking({"kind": "text"}, 0), REVIEW),
]


class TestEveryAskWiresItsTruthfulLines:
    """#107 over every ask there is, rather than over the one that was
    reached first.
    """

    @pytest.mark.parametrize("name,ask,expected", ASKS,
                             ids=[a[0] for a in ASKS])
    def test_every_ask_wires_the_truthful_lines_into_the_callback(self,
            name, ask, expected):
        """The parametrized pins above feed their own line contents, so they
        say nothing about what the six ask methods ACTUALLY wire (#107).
        This one captures each real on_timeout through _blocking_modal and
        fires it against a stacked screen -- both sentences and the raw
        dismissal value are asserted off production code, not test data."""
        app = _timeout_app()
        app._shutting_down = False
        captured = {}

        def fake_blocking(screen, *, on_timeout):
            captured["screen"] = screen
            captured["callback"] = on_timeout
            return None

        app._blocking_modal = fake_blocking          # instance shadow, not a patch
        ask(app)

        assert captured["callback"] is not None
        fired = _Screen()
        app._t = _Rec()
        app._stack = [fired]
        captured["callback"](fired)

        assert fired.dismissed == expected["dismiss_with"], (
            f"{name} must keep its raw timeout dismissal value")
        transcript = "\n".join(app._transcript.lines)
        assert expected["on_timeout_line"] in transcript, (
            f"{name} must write its own no-answer sentence")
        # The gone-screen branch too: swap the stack and fire again.
        app._t.lines.clear()
        app._stack = []
        late = _Screen()
        captured["callback"](late)
        assert "\n".join(app._transcript.lines) == expected["after_line"]


# ---------------------------------------------------------------------------
# ---- #112: every modal is styled, centred, and fits an 80x24 terminal -----
# ---------------------------------------------------------------------------

#: A host key line for the /ssh lists (batch 342): `ssh-keygen -lf` gives
#: it a fingerprint like any other.
_SSH_KEY_LINE = ("[box.example]:2222 ssh-ed25519 "
                 "AAAAC3NzaC1lZDI1NTE5AAAAIBrp9674VRsuSNyu4Pwz3XphVg4rHD+BU0k1xLTPhT8G")


def _ssh_key(kind: str) -> str:
    """A key line of *kind* whose bytes begin with their own type, the
    one thing the parser checks."""
    import base64

    blob = len(kind).to_bytes(4, "big") + kind.encode() + b"\x07" * 64
    return f"[box.example]:2222 {kind} {base64.b64encode(blob).decode()}"


def _modal_cases():
    """(name, screen factory, dialog id), one per ModalScreen subclass in
    the app -- this table SHADOWS those constructors, so a new screen needs
    a row here, and test_the_table_has_a_row_for_every_modal_screen fails
    until it has one. The sign-off appears twice: its empty-candidates
    branch composes the permission dialog, its populated branch the grant
    one."""
    from tui.screens import (
        AccountPickerScreen,
        AgentPickerScreen,
        ClaimsScreen,
        ConfirmScreen,
        GrantPickerScreen,
        MemoryPickerScreen,
        NoticeScreen,
        ProjectKindScreen,
        ProviderFormScreen,
        ProviderPickerScreen,
        QuestionScreen,
        ResumeRunPickerScreen,
        ReviewScreen,
        SecretScreen,
        SessionKillScreen,
        SourcesScreen,
        SshAliasScreen,
        SshFormScreen,
        SshHostKeyScreen,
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
    )
    from tui.setup_screens import (
        QUICK_ROUTE,
        ConnectScreen,
        FinishScreen,
        GroupScreen,
        ModelScreen,
        NoteScreen,
        SandboxScreen,
        StepScreen,
        UpdateScreen,
        WelcomeScreen,
    )

    claim = {"id": "c001", "claim": "Water boils at 100C.",
             "confidence_tier": "HIGH"}
    return [
        ("permission",
         lambda: PermissionScreen("web_search", {"query": "x"}, None),
         "#permission-dialog"),
        ("grant",
         lambda: GrantPickerScreen([("web_search", "Search the web.")]),
         "#grant-dialog"),
        ("signoff-populated",
         lambda: SubagentSignoffScreen("researcher", ["web_search"]),
         "#grant-dialog"),
        ("signoff-empty",
         lambda: SubagentSignoffScreen("bare", []),
         "#permission-dialog"),
        ("question",
         lambda: QuestionScreen("Which database should we use?",
                                ["postgres", "sqlite"], True, True),
         "#question-dialog"),
        # ROADMAP_v3 §113 (WT5): a long list of URLs, bounded.
        ("sources",
         lambda: SourcesScreen(
             "The run could not read 40 sources",
             "\n".join(f"  https://pub.example/{n} -- refused access "
                       f"(HTTP 403)" for n in range(40)),
             ["supplied", "retry", "proceed"],
             ["I've put them in the run's supplied/ folder",
              "I've connected access (a VPN, a proxy): try them again",
              "Proceed without those sources"]),
         "#sources-dialog"),
        ("review",
         lambda: ReviewScreen({"kind": "text", "reason": "Overstates.",
                               "proposed": "Soften."}, 0),
         "#review-dialog"),
        ("claims", lambda: ClaimsScreen([claim]), "#claims-dialog"),
        ("confirm", lambda: ConfirmScreen("Title", "Body text."),
         "#permission-dialog"),
        ("project-kind", lambda: ProjectKindScreen(),
         "#permission-dialog"),
        ("thread-picker", lambda: ThreadPickerScreen([], ""),
         "#thread-dialog"),
        # ROADMAP_v3 §98. The thread picker's dialog and CSS, one level up.
        ("resume-run-picker", lambda: ResumeRunPickerScreen([], ""),
         "#thread-dialog"),
        # ROADMAP_v3 §108 (PW5). The same dialog, for `/usage --run`.
        ("usage-run-picker", lambda: UsageRunPickerScreen([], ""),
         "#thread-dialog"),
        ("agent-picker", lambda: AgentPickerScreen([]),
         "#agent-picker-dialog"),
        ("session-kill", lambda: SessionKillScreen([]),
         "#session-kill-dialog"),
        ("secret", lambda: SecretScreen("Unlock the secrets store"),
         "#permission-dialog"),
        ("notice", lambda: NoticeScreen("Title", "Body text."),
         "#permission-dialog"),
        ("memory-picker",
         lambda: MemoryPickerScreen([("(project) uses pnpm", "id-1")]),
         "#grant-dialog"),
        # ROADMAP_v3 §125. The picker, and the form at its two shapes: a new
        # provider asks for a name, an edited one with a key offers to
        # remove it and to delete the entry.
        ("provider-picker",
         lambda: ProviderPickerScreen(
             [("LOCAL", "LOCAL  --  http://localhost:1234/v1  --  no key")]),
         "#provider-picker-dialog"),
        # ROADMAP_v3 §137 (MA3): /connect chatgpt's saved accounts.
        ("account-picker",
         lambda: AccountPickerScreen(
             [("user-1", "researcher@example.com — in use in this window"),
              ("user-2", "account ...user-2 — signed out")]),
         "#account-picker-dialog"),
        ("provider-form-new", lambda: ProviderFormScreen(),
         "#permission-dialog"),
        ("provider-form-edit",
         lambda: ProviderFormScreen(
             "LOCAL", {"API_URL": "http://localhost:1234/v1",
                       "has_key": True, "is_v1_compatible": True}),
         "#permission-dialog"),
        # ROADMAP_v3 §149 (ST1). /ssh's picker, and its form at its two
        # shapes: a new target with nothing stored, and an edited one that
        # may hold all three secrets, so every Remove box is drawn.
        ("ssh-picker",
         lambda: SshPickerScreen(
             [("box", "box (active) -- me@box.example:22 in /home/me; "
                      "keys or agent only")]),
         "#ssh-picker-dialog"),
        ("ssh-form-new",
         lambda: SshFormScreen(None, {"port": "22"},
                               stored=(False, False, False)),
         "#permission-dialog"),
        ("ssh-form-edit",
         lambda: SshFormScreen(
             "box", {"name": "box", "host": "box.example", "user": "me",
                     "port": "22", "remote_workspace": "/home/me"},
             stored=(None, True, True)),
         "#permission-dialog"),
        # Batch 342 (ST6, ST7): the form's alias list and its host key
        # list, one row each.
        ("ssh-aliases",
         lambda: SshAliasScreen(
             [ssh_targets.Alias("box", "box.example", "me")]),
         "#ssh-alias-dialog"),
        ("ssh-host-keys",
         lambda: SshHostKeyScreen(
             ssh_targets.host_keys(_SSH_KEY_LINE), where="box.example"),
         "#ssh-keys-dialog"),
        # ROADMAP_v4 §177 (CV16, CV18): the settings list, and the editor
        # once for each shape a setting has.
        ("settings",
         lambda: SettingsScreen(SettingsSource(
             rows=config_edit.catalogue, search=config_edit.search,
             marks=lambda row: Marks(confirms=row.authority),
             edit=lambda name, add="": None)),
         "#settings-dialog"),
        *((f"setting-{name}",
           lambda name=name, add=add: SettingEditor(
               config_edit.find(name), config_edit.explain(name, typed=False),
               lambda key, value: "", add),
           "#setting-dialog")
          for name, add in (
              ("max_output_tokens", ""), ("redact_tool_outputs", ""),
              ("shell_approval_mode", ""), ("preset", ""),
              ("read_only_commands", ""), ("ensemble_models", ""),
              ("confidence_tier_thresholds", ""), ("default_model", ""),
              ("tools.shell", ""), ("sites.domains.new", "domains"),
              ("models.new.context_window", "context_window"))),
        # ROADMAP_v4 §178: the installer's screens, on a draft of their own.
        *((f"setup-{name}", make, dialog) for name, make, dialog in (
            ("step", lambda: StepScreen(_setup_owner(), _SETUP_PLACE),
             "#setup-dialog"),
            ("welcome", lambda: WelcomeScreen(_setup_owner()),
             "#setup-dialog"),
            ("note", lambda: NoteScreen(_setup_owner(), _SETUP_PLACE),
             "#setup-dialog"),
            ("connect", lambda: ConnectScreen(_setup_owner(), _SETUP_PLACE),
             "#setup-dialog"),
            ("model", lambda: ModelScreen(_setup_owner(), _SETUP_PLACE),
             "#setup-dialog"),
            ("sandbox", lambda: SandboxScreen(_setup_owner(), _SETUP_PLACE),
             "#setup-dialog"),
            ("group", lambda: GroupScreen(_setup_owner(), _SETUP_PLACE,
                                          group="Spending and limits"),
             "#settings-dialog"),
            ("finish", lambda: FinishScreen(
                _setup_owner(QUICK_ROUTE), _SETUP_PLACE), "#setup-dialog"),
            ("update", lambda: UpdateScreen(_setup_owner(), [
                setup.New(f"setting_{index}", 1, 2, False, True)
                for index in range(30)]), "#setup-dialog"))),
    ]


_SETUP_PLACE = "Full setup, step 9 of 15"


def _setup_owner(route=""):
    """A run of the installer with more to list than fits a small terminal."""
    from tui.setup_screens import Host, Setup

    def nothing(*args, **kwargs):
        return None

    owner = Setup(None, Host(
        connect=nothing, keys_go="Saved in your encrypted store.",
        custom=nothing,
        offers=lambda: [(f"p{index}", f"Provider {index}", "Paste a key")
                        for index in range(20)],
        connected=lambda: ["DEEPSEEK", "OPENAI"], edit=nothing, work=nothing,
        finish=nothing, confirm=nothing,
        reset=nothing, say=nothing), provider="OPENAI")
    owner.route = route
    for name, value in (("max_steps", 77), ("max_output_tokens", 9000),
                        ("effort", "low"), ("max_image_bytes", 1000)):
        owner.draft.set(name, value)
    return owner


def _modal_screen_classes():
    """Every ModalScreen subclass this app defines, wherever it lives.

    Walked from `ModalScreen.__subclasses__()` after importing the app, so a
    modal declared outside tui/screens.py is found too. Textual's own modals
    (the command palette is one) are left out by module.
    """
    from textual.screen import ModalScreen

    import tui.app  # noqa: F401 -- defines or imports every screen

    found, pending = set(), [ModalScreen]
    while pending:
        for cls in pending.pop().__subclasses__():
            pending.append(cls)
            if cls.__module__.split(".")[0] == "tui":
                found.add(cls)
    return found


class TestEveryModalIsStyledCentredAndFits:
    """#112. Every modal at its smallest: styled, centred, and inside an
    80x24 terminal.
    """

    def test_the_table_has_a_row_for_every_modal_screen(self):
        """Batch 179. The sweep below only sees the screens `_modal_cases()`
        lists, and since September three were missing: the run picker, the
        kill picker, and `SecretScreen` -- the last with no `align` rule, so
        every masked prompt (an API key, the secrets store's passphrase, the
        hosted sign-in's code) opened in the top-left corner. Nothing went
        red, because the table's docstring was the only thing asking for a
        row. This makes the table answer to the screens instead.

        Both directions, because "nothing is missing" is also what a walk
        that found no screens at all would report."""
        defined = _modal_screen_classes()
        listed = {type(make()) for _name, make, _dialog in _modal_cases()}
        missing = sorted(cls.__name__ for cls in defined - listed)
        unseen = sorted(cls.__name__ for cls in listed - defined)

        assert not missing, (
            f"{', '.join(missing)} has no row in _modal_cases(), so nothing "
            f"checks that it is centred, bounded and styled (#112)")
        assert not unseen, (
            f"the walk did not find {', '.join(unseen)}, which the table "
            f"lists -- it is looking in the wrong place, and a screen it "
            f"cannot see is a screen it cannot ask a row for")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("name,make_screen,dialog_id", _modal_cases(),
                             ids=[c[0] for c in _modal_cases()])
    async def test_every_modal_is_centred_bounded_and_styled(self,
            name, make_screen, dialog_id):
        """/112's durable half: nothing noticed when a screen shipped without
        its stylesheet rules -- ReviewScreen had none at all and four more
        sat pinned to the top-left corner. Every modal must render INSIDE
        the default 80x24 viewport, centred, with a border and a surface
        background, so a consent surface's buttons cannot fall off-screen."""
        from textual.color import Color

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await app.push_screen(make_screen())
            await pilot.pause()

            dialog = app.screen.query_one(dialog_id)
            r = dialog.region

            assert r.x >= 0 and r.y >= 0, f"{name} starts off-screen"
            assert r.x + r.width <= 80, f"{name} overflows to the right"
            assert r.y + r.height <= 24, (
                f"{name} is {r.height} rows tall on a 24-row terminal; "
                "its bottom rows (often the buttons) are unreachable")

            assert abs(r.x - (80 - r.width) / 2) <= 1, f"{name} not centred"
            assert abs(r.y - (24 - r.height) / 2) <= 1, f"{name} not centred"

            edges = list(dialog.styles.border)
            assert any(edge[0] for edge in edges), (
                f"{name} has no border rule at all")
            assert dialog.styles.background != Color(0, 0, 0, 0), (
                f"{name} has no background rule")


    @pytest.mark.asyncio
    @pytest.mark.parametrize("name,make_screen,dialog_id", _modal_cases(),
                             ids=[c[0] for c in _modal_cases()])
    async def test_every_modal_actually_draws_its_body(self,
            name, make_screen, dialog_id):
        """#112's durable half, one layer in (§46, EP1).

        That test pinned where a dialog SITS. This one pins that the text
        inside it occupies rows, because four of these did not: `permission`,
        `signoff-empty`, `confirm` and `project-kind` all share
        #permission-dialog, whose middle grid row was `1fr` inside a
        `height: auto` container -- which resolves to zero. Measured against
        HEAD in a worktree: `#permission-params` at `region.height == 0` and
        `virtual_size.height == 0` on all four, with 10, 35, 85 and 277
        characters of content respectively. Every approval prompt, the
        subagent sign-off, /init's confirmation and /init's project-kind
        question drew their titles, their buttons and none of their
        substance.

        Nothing saw it because every other assertion about these screens
        reads the widget's VISUAL -- the string it was built from, which a
        widget of zero height still reports in full.
        A consent surface is a thing a person LOOKS AT, so the assertion
        has to be about what was drawn.
        """
        from textual.widgets import Label, ListView, SelectionList, Static

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await app.push_screen(make_screen())
            await pilot.pause()
            await pilot.pause()

            invisible = []
            for widget in app.screen.query_one(dialog_id).query("*"):
                if not isinstance(widget, (Static, Label, ListView,
                                           SelectionList)):
                    continue
                try:
                    content = _plain(widget)
                except Exception:  # noqa: BLE001 -- lists carry no visual
                    content = "rows"
                if content.strip() and widget.region.height == 0:
                    invisible.append(widget.id or type(widget).__name__)

        assert not invisible, (
            f"{name}: {', '.join(invisible)} carries text and was allocated "
            "no rows -- it is absent from the rendered modal, not merely "
            "scrolled out of it")



# ---------------------------------------------------------------------------
# ---- batch 49: the same screens, with content that OVERFLOWS them ---------
# ---------------------------------------------------------------------------
#
# _modal_cases() above is every screen at its SMALLEST: "Body text.", one
# claim, two short options. Every one of them fit, so three parametrised
# tests were green while nine of these shapes were losing buttons off the
# bottom -- the domain was too small to fail, which is the same trap the
# batch 15 citation check hit from the other side.
#
# Content here is sized from what these screens actually receive: a shell
# notice and a stated reason are two or three wrapped lines each, /init
# confirms a list of files, a sign-off offers a subagent's whole gated set,
# and an ask_user option is whatever the model wrote.

_LONG_OPTION = ("Create `/workspace/.venv` and leave it in place after the "
                "task so the next run does not have to build it again")
_NOTICE = ("SANDBOXED: not a read-only command -- it can run code, so it runs "
           "in a sandbox. Runs in a Docker container, workspace mounted at "
           "/workspace.")
_REASON = ("Checking the sandbox mount table to answer the user question "
           "about whether the host workspace path is visible from inside "
           "the container.")
# The hosted sign-in's fallback link, at the length a real one has: the
# state alone is 43 characters, so the link wraps over several rows.
_SIGN_IN_URL = ("https://www.modelscope.ai/oauth/authorize?client_id="
                "00000000-0000-4000-8000-000000000000&redirect_uri=https%3A%2F"
                "%2Fexample-studio.ms.fun%2Fauth%2Fcallback&response_type=code"
                "&scope=openid+api-inference&state=" + "s" * 43)


def _overflowing_modal_cases():
    """The same constructors, given enough to outgrow the dialog."""
    from tui.screens import (
        AccountPickerScreen,
        ClaimsScreen,
        ConfirmScreen,
        GrantPickerScreen,
        MemoryPickerScreen,
        ProviderPickerScreen,
        QuestionScreen,
        ReviewScreen,
        SecretScreen,
        SshAliasScreen,
        SshFormScreen,
        SshHostKeyScreen,
        SshPickerScreen,
        SubagentSignoffScreen,
    )

    claim = {"id": "c001", "text": "Water boils at 100C.",
             "confidence_tier": "HIGH"}
    return [
        ("permission-shell-long",
         lambda: PermissionScreen(
             "shell", {"command": "cat /proc/self/mountinfo",
                       "rationale": _REASON},
             _NOTICE, _REASON, "cat /proc/self/mountinfo"),
         "#permission-dialog"),
        ("permission-long-payload",
         lambda: PermissionScreen("remember", {"text": "x" * 400,
                                               "rationale": _REASON},
                                  _NOTICE, _REASON, None),
         "#permission-dialog"),
        ("grant-long",
         lambda: GrantPickerScreen([(f"tool_{i}", "does a thing")
                                    for i in range(20)]),
         "#grant-dialog"),
        ("signoff-long",
         lambda: SubagentSignoffScreen("researcher",
                                       [f"tool_{i}" for i in range(20)]),
         "#grant-dialog"),
        ("question-single-long",
         lambda: QuestionScreen(
             "Where should the venv be created, and what should I do with "
             "it after the task is finished and the sandbox is torn down?",
             [_LONG_OPTION, _LONG_OPTION[:60], _LONG_OPTION[:40],
              _LONG_OPTION[:90]], False, True),
         "#question-dialog"),
        ("question-multi-long",
         lambda: QuestionScreen(
             "Which of these steps should we run before finishing the release "
             "and handing the workspace back?",
             ["Keep the existing configuration in ~/.config/venastine/"
              "settings.json and merge new keys alongside it",
              _LONG_OPTION, _LONG_OPTION[:60], _LONG_OPTION[:40]], True, True),
         "#question-dialog"),
        ("review-long",
         lambda: ReviewScreen({"kind": "text", "reason": "x " * 120,
                               "proposed": "y " * 120, "severity": "high"},
                              1, 3),
         "#review-dialog"),
        ("claims-long",
         lambda: ClaimsScreen([dict(claim, id=f"c{i:03d}")
                               for i in range(20)]),
         "#claims-dialog"),
        ("confirm-long",
         lambda: ConfirmScreen("Write these files?",
                               "\n".join(f"docs/file_{i}.md"
                                          for i in range(30))),
         "#permission-dialog"),
        ("secret-sign-in",
         lambda: SecretScreen("Paste the code the sign-in page showed you",
                              f"If no page opened: {_SIGN_IN_URL}",
                              confirm_label="Connect"),
         "#permission-dialog"),
        # ROADMAP_v3 §59: forty memories at the picker's longest row.
        ("memory-picker-long",
         lambda: MemoryPickerScreen([(("(project) " + "x" * 160)[:160],
                                      f"id-{i}") for i in range(40)]),
         "#grant-dialog"),
        # ROADMAP_v3 §125: thirty providers, each at a long base URL.
        ("provider-picker-long",
         lambda: ProviderPickerScreen(
             [(f"P{i}", f"P{i}  --  https://{'x' * 90}.example/v1  --  "
                        f"key held") for i in range(30)]),
         "#provider-picker-dialog"),
        # ROADMAP_v3 §137: thirty accounts, each at a long email.
        ("account-picker-long",
         lambda: AccountPickerScreen(
             [(f"user-{i}", f"{'x' * 90}{i}@example.com — signed in")
              for i in range(30)]),
         "#account-picker-dialog"),
        # ROADMAP_v3 §149: thirty targets at long hosts, and a form reopened
        # after a refused save (ST19) with a long reason under it and a
        # host key of three long lines.
        ("ssh-picker-long",
         lambda: SshPickerScreen(
             [(f"t{i}", f"t{i} -- me@{'x' * 90}.example:22 in /srv; "
                        f"stored: login password") for i in range(30)]),
         "#ssh-picker-dialog"),
        ("ssh-form-refused",
         lambda: SshFormScreen(
             "box", {"name": "box", "host": "x" * 120, "user": "me",
                     "port": "2222", "remote_workspace": "/" + "y" * 120,
                     "host_key": "\n".join("[box]:2222 ssh-ed25519 " + "A" * 200
                                           for _ in range(3))},
             stored=(True, True, True),
             error="The secrets store stayed locked. " * 6),
         "#permission-dialog"),
        # Batch 342: thirty aliases at long addresses, and the host key
        # list at its tallest -- three keys under the warning that none
        # of them is the pinned one (ST33).
        ("ssh-aliases-long",
         lambda: SshAliasScreen(
             [ssh_targets.Alias(f"a{i}", f"{'x' * 90}.example", "me",
                                2222, "~/.ssh/" + "k" * 60)
              for i in range(30)]),
         "#ssh-alias-dialog"),
        ("ssh-host-keys-changed",
         lambda: SshHostKeyScreen(
             ssh_targets.host_keys("\n".join(
                 _ssh_key(kind) for kind in (
                     "ssh-ed25519", "ecdsa-sha2-nistp256", "ssh-rsa"))),
             where="[" + "x" * 90 + ".example]:2222",
             pinned=_SSH_KEY_LINE),
         "#ssh-keys-dialog"),
    ]


_DECISION_CASES = _modal_cases() + _overflowing_modal_cases()


class TestTheSameScreensWithContentThatOverflows:
    """Batch 49. The same constructors given enough to outgrow the
    dialog -- the domain the smallest-content cases were too small
    to reach.
    """

    @pytest.mark.asyncio
    @pytest.mark.parametrize("size", [(80, 24), (100, 30), (160, 45)],
                             ids=["floor", "medium", "large"])
    @pytest.mark.parametrize("name,make_screen,dialog_id", _DECISION_CASES,
                             ids=[c[0] for c in _DECISION_CASES])
    async def test_every_modal_keeps_its_decision_on_screen(self,
            name, make_screen, dialog_id, size):
        """Batch 49, and the assertion this file did not have.

        #112 pinned where the DIALOG sits and §46 pinned that its body draws
        rows. Neither could see the buttons, and the buttons are the only
        part of a consent surface that does anything -- so `shell`'s approval
        modal shipped with no Allow and no Deny at all, and the user who
        reported it was looking at an empty band where they had been.

        One defect, nine shapes. A dialog is `height: auto` with a
        `max-height`, its body could outgrow both, and the buttons are the
        LAST children -- so the buttons are what the clip takes. Measured
        before the fix: `shell` and any payload over ~5 lines lost both,
        /init's confirmation and its project-kind question lost both, the
        grant picker lost its only confirm, the sign-off lost both, the
        review modal lost three of four (Refine, Reject, Reject the rest --
        every answer except Accept), and the question modal lost Answer and
        Discuss instead.

        A DECISION button must be visible without scrolling. An OPTION
        button inside a bounded scroll region only has to be REACHABLE --
        that is what the region is for, and conflating the two would forbid
        the scrolling that makes four long options fit at all.
        """
        from textual.widgets import Button

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=size) as pilot:
            app.push_screen(make_screen(), lambda _a: None)
            await pilot.pause()
            await pilot.pause()

            dialog = app.screen.query_one(dialog_id)
            content = dialog.content_region
            clipped, unreachable = [], []
            for button in app.screen.query(Button):
                box, node = None, button.parent
                while node is not None and node is not dialog:
                    if isinstance(node, ScrollBox):
                        box = node
                        break
                    node = node.parent
                if box is None:
                    if not content.contains_region(button.region):
                        clipped.append(button.id)
                elif box.virtual_size.height > box.region.height + box.max_scroll_y:
                    unreachable.append(button.id)
            app.screen.dismiss(None)
            await pilot.pause()

        assert not clipped, (
            f"{name} at {size[0]}x{size[1]}: {', '.join(clipped)} is outside "
            f"the dialog it belongs to. A modal that asks a question and hides "
            f"the answers is worse than one that never rendered -- it looks "
            f"finished.")
        assert not unreachable, (
            f"{name} at {size[0]}x{size[1]}: {', '.join(unreachable)} cannot be "
            f"scrolled to inside its own box, so it is truncated rather than "
            f"below the fold (§46, EP3)")


    @pytest.mark.asyncio
    @pytest.mark.parametrize("box_id,short,long", [
        ("#permission-params-box", {"q": "x"}, {"q": "x" * 900}),
        ("#permission-command-box", {"q": "x"}, {"q": "x"}),
    ], ids=["payload", "command"])
    async def test_a_bounded_box_reserves_its_bound_not_its_content(self,
            box_id, short, long):
        """Batch 49. The toolkit fact the whole fix rests on, pinned on its
        own so a survivor is legible when the sheet above goes red.

        BOTH boxes, because a definite height on the command block survived
        the first mutation pass: it reserves four rows for a one-line command
        and the dialog is still inside itself, so nothing failed -- the waste
        is real and invisible, and the next person to copy the spelling
        copies it to the payload box where it is not.

        §46 bounded the payload with a DEFINITE `height`, having measured a
        scrollable container at `height: auto` rendering zero rows. The zero
        was EP1's `1fr` ROW -- measured again with the row `auto`, `height:
        auto` draws its content and `height: auto; max-height: N` draws N.

        A definite height bounds what the box DRAWS and not what its parent
        RESERVES, so the row kept the payload's full height and pushed the
        decision bar out of the dialog. `auto` with a `max-height` reports
        the bound upward instead, and the two halves of that are what this
        asserts: it SHRINKS below the bound for a short payload -- which the
        definite height never did, and which is what tells the two spellings
        apart -- and it STOPS at the bound for a long one, with every hidden
        row still scrollable.
        """
        # The command box only exists when a tool declares a headline, so the
        # two cases differ in what makes the block long: the payload grows
        # with `params`, the pinned command with the command itself.
        headline = "echo hi" if box_id == "#permission-command-box" else None
        long_headline = ("docker run --rm -v /workspace:/workspace -w "
                         "/workspace --env-file /workspace/.env --network none "
                         "python:3.13 bash -c 'pip install -q ruff pytest && "
                         "ruff check . --output-format concise && python -m "
                         "pytest -q tests/ -x --tb=short --maxfail=1 && echo "
                         "the-command-is-long-enough-to-need-five-rows-here'")
        if headline is None:
            long_headline = None

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            app.push_screen(
                PermissionScreen("web_search", short, None, "short", headline),
                lambda _a: None)
            await pilot.pause()
            await pilot.pause()
            small = app.screen.query_one(box_id)
            small_rows = small.region.height
            small_content = small.virtual_size.height
            small_dialog = app.screen.query_one("#permission-dialog").region.height
            app.screen.dismiss(None)
            await pilot.pause()

            app.push_screen(
                PermissionScreen("web_search", long, None, "short",
                                 long_headline or headline),
                lambda _a: None)
            await pilot.pause()
            await pilot.pause()
            big = app.screen.query_one(box_id)
            rows, content, reachable = (big.region.height,
                                        big.virtual_size.height, big.max_scroll_y)
            big_dialog = app.screen.query_one("#permission-dialog").region.height
            bound = int(big.styles.max_height.value)
            app.screen.dismiss(None)
            await pilot.pause()

        assert small_rows == small_content, (
            "the box did not shrink to a short payload, so it is carrying a "
            "definite height again -- which is the spelling that reserves rows "
            "its parent then cannot give the buttons")
        assert small_rows < bound and small_dialog <= big_dialog, (
            "this fixture no longer distinguishes a short block from a long "
            "one, so it cannot test the shrinking")
        assert rows == bound, f"a {content}-row payload drew {rows} rows, not {bound}"
        assert rows + reachable == content, (
            f"{content} rows of payload, {rows} shown, {reachable} scrollable -- "
            "the remainder is truncated, not below the fold")


# ---------------------------------------------------------------------------
# ---- batch 49: what focus LOOKS like, and where it starts ----------------
# ---------------------------------------------------------------------------

#: (name, factory, the id focus must land on). `None` means "not a Button":
#: GrantPickerScreen and ProjectKindScreen have no declining button -- escape
#: is the decline on both -- so there is nothing to focus that would make
#: Enter safe, and focusing the affirmative one for consistency would be the
#: exact inversion the rest of this table exists to prevent.
def _focus_cases():
    from tui.screens import (
        ConfirmScreen,
        GrantPickerScreen,
        MemoryPickerScreen,
        ProjectKindScreen,
        ReviewScreen,
        SubagentSignoffScreen,
    )
    return [
        ("permission", lambda: PermissionScreen("shell", {"c": "x"}, None,
                                                "r", "echo hi"), "deny"),
        ("permission-plain", lambda: PermissionScreen("remember", {"t": "x"},
                                                      None, "r"), "deny"),
        ("confirm", lambda: ConfirmScreen("Write these?", "a.md\nb.md"),
         "deny"),
        ("signoff-empty", lambda: SubagentSignoffScreen("bare", []),
         "signoff-refuse"),
        ("signoff-full", lambda: SubagentSignoffScreen("r", ["web_search"]),
         "signoff-refuse"),
        ("review", lambda: ReviewScreen({"kind": "text", "reason": "r",
                                         "proposed": "p"}, 0),
         "review-reject"),
        ("grant", lambda: GrantPickerScreen([("web_search", "Search.")]),
         None),
        ("project-kind", lambda: ProjectKindScreen(), None),
        # ROADMAP_v3 §59. It has a Cancel, and focus still starts on the
        # LIST: Enter there only ticks, and the decline that guards the
        # deletion is the confirm that follows, focused on No.
        ("memory-picker",
         lambda: MemoryPickerScreen([("(project) uses pnpm", "id-1")]),
         None),
    ]


class TestWhatFocusLooksLikeAndWhereItStarts:
    """Batch 49. Where focus starts on a consent surface, and what it
    looks like once it is there.
    """

    @pytest.mark.asyncio
    @pytest.mark.parametrize("name,make_screen,expected", _focus_cases(),
                             ids=[c[0] for c in _focus_cases()])
    async def test_a_consent_surface_opens_focused_on_the_declining_answer(self,
            name, make_screen, expected):
        """Batch 49. Whichever widget holds focus is what Enter fires, and
        ConfirmScreen -- /init asking whether to write a set of files --
        opened focused on its affirmative button, because a plain `Static`
        body is not focusable and the Yes button was therefore the first
        thing that was. So Enter said yes.

        The declining answer costs nothing when it is pressed by accident,
        which is the whole argument, and it is already recorded one door
        along: GrantPickerScreen ships every option unticked so that "the
        convenient action must not be the permissive one". A key a person
        presses without looking is more convenient than a tick.

        Two screens are `None` deliberately. Neither has a declining BUTTON
        -- escape declines on both -- so there is nothing here to make Enter
        safe, and the assertion is the weaker one that matters: focus must
        not be sitting on an answer.
        """
        from textual.widgets import Button

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.push_screen(make_screen(), lambda _a: None)
            await pilot.pause()
            await pilot.pause()
            focused = app.screen.focused
            app.screen.dismiss(None)
            await pilot.pause()

        if expected is None:
            assert not isinstance(focused, Button), (
                f"{name} has no declining button, so Enter must not be sitting "
                f"on an answer -- it is on {focused.id!r}")
        else:
            assert focused is not None and focused.id == expected, (
                f"{name} opens focused on {getattr(focused, 'id', None)!r}, so "
                f"Enter answers with that. It must be {expected!r}.")


    @pytest.mark.asyncio
    @pytest.mark.asyncio
    @pytest.mark.parametrize("bar_id,make_screen", [
        ("#permission-buttons",
         lambda: PermissionScreen("shell", {"c": "x"}, None, "r", "echo hi")),
        ("#question-buttons",
         lambda: QuestionScreen("Which?", ["a", "b"], False, True)),
    ], ids=["permission", "question"])
    async def test_the_decision_bar_is_centred_in_its_dialog(self, bar_id, make_screen):
        """Batch 49, and the second half of what was reported.

        The dialog was centred and its contents were not. Allow and Deny were
        two cells of a two-column Grid, and a Grid places a widget at the LEFT
        of its cell -- so a 16-wide Allow sat flush against the padding while
        a 16-wide Deny left ~22 dead columns beside it, and the modal read as
        though its right border were too far out. Measured before the fix at
        x=8 and x=51 in a region ending at 91.

        The assertion is on the GAPS rather than on the CSS, because `align:
        center middle` is one of several spellings that would satisfy it and
        none of them is the claim -- the claim is that the two answers sit
        symmetrically in the box that asks the question.
        """
        from textual.widgets import Button

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(90, 30)) as pilot:
            app.push_screen(make_screen(), lambda _a: None)
            await pilot.pause()
            await pilot.pause()
            bar = app.screen.query_one(bar_id)
            buttons = sorted(bar.query(Button), key=lambda b: b.region.x)
            region = bar.content_region
            left = buttons[0].region.x - region.x
            right = region.right - (buttons[-1].region.x + buttons[-1].region.width)
            app.screen.dismiss(None)
            await pilot.pause()

        assert abs(left - right) <= 1, (
            f"{bar_id} has {left} columns to the left of its first button and "
            f"{right} to the right of its last, so the answers are not centred "
            f"in the dialog that is centred around them")


    @pytest.mark.asyncio
    async def test_a_focused_button_is_not_drawn_in_reverse(self):
        """Batch 49. Textual's Button sets `text-style:
        $button-focus-text-style` when focused and this theme resolves that
        to `reverse`, which inverts the LABEL and nothing else -- so a
        focused green Allow drew its word green-on-white and read as a
        highlighted selection rather than as where the keyboard was. The
        replacement tints the whole button, which is the thing a person
        looks at.

        Asserted on the RESOLVED style rather than on the stylesheet text,
        because the rule has to WIN against a DEFAULT_CSS nested `&:focus`
        -- reading app.tcss would pass whether or not it did.
        """
        from textual.widgets import Button

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.push_screen(
                PermissionScreen("web_search", {"q": "x"}, None), lambda _a: None)
            await pilot.pause()
            allow = app.screen.query_one("#allow", Button)
            allow.focus()
            await pilot.pause()
            style = str(allow.styles.text_style)
            tint = allow.styles.background_tint
            app.screen.dismiss(None)
            await pilot.pause()

        assert "reverse" not in style, (
            f"a focused button is drawn with {style!r}; `reverse` swaps the "
            "label's colours and nothing else, which is the look that was "
            "reported as an oddly highlighted Allow")
        assert tint is not None and tint.a > 0, (
            "dropping `reverse` left nothing in its place, so a focused button "
            "is now indistinguishable from an unfocused one")


    @pytest.mark.asyncio
    async def test_the_answer_box_lines_up_with_the_options(self):
        """Batch 49. Textual's Input takes a `tall` border on all four sides
        and a Button takes one on the top and bottom only, so two widgets at
        the same `x` drew their left edges a column apart -- close enough to
        read as a mistake and far enough to see.

        Fixed by taking the Input's side edges off rather than giving the
        Buttons two they do not want, so the assertion is about both: same
        box, same edge.
        """
        from textual.widgets import Button, Input

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(90, 30)) as pilot:
            app.push_screen(
                QuestionScreen("Where should the venv go?",
                               ["in the workspace", "somewhere ephemeral"],
                               False, True),
                lambda _a: None)
            await pilot.pause()
            await pilot.pause()
            option = app.screen.query_one("#question-opt-0", Button)
            box = app.screen.query_one("#question-text", Input)
            option_x, box_x = option.region.x, box.region.x
            edges = (box.styles.border_left[0], box.styles.border_right[0],
                     option.styles.border_left[0], option.styles.border_right[0])
            app.screen.dismiss(None)
            await pilot.pause()

        assert option_x == box_x, (
            f"the option buttons start at column {option_x} and the answer box "
            f"at {box_x}")
        assert not any(edges), (
            f"one of these two still draws a side border ({edges}), so their "
            "left edges are a column apart however their boxes line up")


    @pytest.mark.asyncio
    async def test_an_option_at_the_cap_still_fits_two_lines(self):
        """Batch 49. `ask_user.MAX_OPTION_CHARS` is a claim about GEOMETRY --
        that an option that long is two wrapped lines on the narrowest
        terminal this project supports -- so it is measured here rather than
        asserted from the constant, which would pass for any number at all.

        Three shapes, because word length decides where the wrap falls and
        the cap has to hold for the worst: prose, twenty-character words, and
        an unbroken run with no break opportunity. Measured at 105
        characters, the first and third stay at two rows and the second goes
        to three -- which is where 100 came from.

        Four options, so the scrollbar is present and each button is 58
        columns rather than 60. That gutter is the difference between the cap
        holding and not.
        """
        from textual.widgets import Button

        from tools.builtin.ask_user import MAX_OPTION_CHARS

        cap = MAX_OPTION_CHARS
        words = " ".join(f"workspace_directory_{i}" for i in range(8))[:cap]
        prose = ("Create the virtual environment inside the workspace directory "
                 "and leave it there after the task finishes so it is reused")[:cap]
        # DIFFERENT lengths, which is the reported symptom: at `width: auto`
        # four options of the same length are four buttons of the same width,
        # so a fixture built from equal-length strings cannot fail. Two long,
        # two short.
        options = [words, prose, "x" * cap, "leave it"]

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            app.push_screen(QuestionScreen("Where should the venv go?", options,
                                           False, True), lambda _a: None)
            await pilot.pause()
            await pilot.pause()
            buttons = [app.screen.query_one(f"#question-opt-{i}", Button)
                       for i in range(len(options))]
            rows = [b.region.height - 2 for b in buttons]
            widths = {b.region.width for b in buttons}
            # scrollable_content_region, not content_region: the scrollbar
            # takes two columns from what the children actually get, and a
            # full-width button is as wide as what is left.
            available = app.screen.query_one(
                "#question-options").scrollable_content_region.width
            app.screen.dismiss(None)
            await pilot.pause()

        assert all(row <= 2 for row in rows), (
            f"an option of {cap} characters wrapped to {rows} content rows, so "
            f"MAX_OPTION_CHARS is claiming a bound the modal does not have -- "
            f"lower it, or widen #question-dialog")
        assert widths == {available}, (
            f"the option buttons are {sorted(widths)} columns wide inside a "
            f"{available}-column region. They were `width: auto` until batch 49, "
            f"which is what made a long one truncate at the dialog edge and a "
            f"set of them ragged -- so the assertion is that each one FILLS the "
            f"region, not merely that they agree with each other, which they "
            f"also did when they were all as wide as their labels")

    @pytest.mark.asyncio
    async def test_a_long_multi_select_option_is_shown_whole_as_the_highlight_moves(self):
        """Issue #508. A multi-select option is a SelectionList row, which
        clips at the list's width: a 78-character option showed about 52
        characters and ended in an ellipsis, and two options that differ
        only in their last word looked the same. The highlighted option is
        now shown in full beneath the list, so moving the highlight must
        show each option whole, and the two words that differ must both be
        on screen.
        """
        from tui.screens import QuestionScreen

        first = ("Create the virtual environment inside the workspace and "
                 "keep it for later runs")
        second = ("Create the virtual environment inside the workspace and "
                  "keep it for later tasks")
        # The 100-character case: a path that word-wraps to THREE rows at the
        # dialog's 60-column interior, which two rows clipped.
        path = ("Keep the existing configuration in ~/.config/venastine/"
                "settings.json and merge new keys alongside it")
        options = [first, second, path]
        assert len(first) > 52 and len(second) <= 100
        assert len(path) == 100

        def drawn_detail(app) -> str:
            # What the compositor draws, row by row, with the whitespace the
            # wrap put between words taken out, so a word split across rows
            # still compares whole. A clamped detail draws fewer rows, and
            # the words in the rows it does not draw are missing here.
            found = app.screen.query("#question-detail")
            if not found:
                return ""
            detail = found.first()
            assert detail.region.height > 0, (
                "#question-detail is clamped to no rows on screen")
            rows = [detail.render_line(y).text
                    for y in range(detail.size.height)]
            return "".join("".join(rows).split())

        app = VenastineApp("ANTHROPIC", "test-model", {})
        drawn = []
        async with app.run_test(size=(80, 24)) as pilot:
            app.push_screen(
                QuestionScreen("Where should the venv go?", options,
                               True, False),
                lambda _a: None)
            await pilot.pause()
            await pilot.pause()
            drawn.append(drawn_detail(app))
            for _ in options[1:]:
                await pilot.press("down")
                await pilot.pause()
                drawn.append(drawn_detail(app))
            app.screen.dismiss(None)
            await pilot.pause()

        for option, on_screen in zip(options, drawn):
            assert "".join(option.split()) in on_screen, (
                f"the highlighted option is not shown whole on screen: "
                f"{option!r} drew as {on_screen!r}")

# ---------------------------------------------------------------------------
# ---- §46 (EP1/EP3): the modal's subject must be ON SCREEN -----------------
# ---------------------------------------------------------------------------
#
# These assert on the RENDERED REGION, not on the string the widget was
# built from, and that distinction is the whole reason the defect shipped.
# Every modal assertion in test_rationale.py reads
# the widget's own visual -- the text it was CONSTRUCTED with,
# which a widget of zero height still reports in full. That is exactly
# what #permission-params was, so every one of those tests was green
# while the modal drew its title, its buttons, and none of its
# substance. A consent surface is a thing a person LOOKS AT; a test that
# cannot fail on what is visible is not testing consent.


def _visible_rows(widget) -> int:
    """How many rows of *widget* the terminal is actually showing."""
    return widget.region.height


class TestTheModalsSubjectIsOnScreen:
    """EP1/EP3. The thing a modal is asking about has to be visible
    without scrolling.
    """

    @pytest.mark.asyncio
    async def test_the_command_is_visible_without_scrolling(self):
        """The regression, reproducing the reported call exactly.

        The command used to live only inside the JSON payload, in a block
        that rendered at zero height (see
        test_every_modal_actually_draws_its_body) -- so a user reported that
        the command was visible in the transcript and nowhere on the modal
        asking them to approve it. EP1 pins it above that block, outside the
        scroll region, where no payload length can displace it.

        This measures the one thing that matters: that a person answering
        the prompt can SEE what they are answering about. Not that the
        string exists somewhere in the widget tree -- that was true
        throughout.
        """
        from tui.app import VenastineApp
        from tui.screens import PermissionScreen

        command = "cat /proc/self/mountinfo"
        notice = ("HOST_READ: reads 'cat' with an argument outside the "
                  "workspace, which no container can see. Runs on the "
                  "HOST, with your own file access.")
        reason = ("Checking the sandbox mount table to answer the user "
                  "question about whether the host workspace path is "
                  "visible from inside the container.")

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.push_screen(
                PermissionScreen("shell",
                                 {"command": command, "rationale": reason},
                                 notice, reason, command),
                lambda _a: None)
            await pilot.pause()
            await pilot.pause()

            pinned = app.screen.query_one("#permission-command")
            box = app.screen.query_one("#permission-command-box")
            drawn = _plain(pinned)
            rows = _visible_rows(box)
            content = box.virtual_size.height
            dialog = app.screen.query_one("#permission-dialog")
            region = dialog.region
            app.screen.dismiss(False)
            await pilot.pause()

        assert drawn == command, (
            "the pinned block is not showing the command verbatim")
        assert rows >= 1, (
            "the command block was allocated no rows at all -- it is on the "
            "screen only in the sense the old payload was")
        assert content <= rows, (
            f"the command wraps to {content} rows and only {rows} are shown, "
            "so a reader has to scroll to see the whole of what they are "
            "approving -- this one is short enough to fit")

        # It must still fit the floor the geometry test pins, WITH the extra
        # row -- adding the block would otherwise buy visibility here and
        # lose the buttons off the bottom on a small terminal.
        assert region.y + region.height <= 24, (
            f"the dialog grew to {region.height} rows on a 24-row terminal")
        assert region.x + region.width <= 80


    @pytest.mark.asyncio
    async def test_what_does_not_fit_the_payload_block_can_be_scrolled_to(self):
        """EP3, and the half of it that is not about focus.

        `Static` + `max-height` + `overflow-y: auto` reads as "clip it and
        let them scroll", and does neither: a Static's `virtual_size`
        follows its clamped box rather than its text, so `max_scroll_y` is
        0 and the hidden rows are not below the fold -- they are gone.
        Measured before the fix at nine lines of content in a seven-row
        block with End doing nothing.

        So this asserts the property that matters -- every line of the
        payload is reachable -- rather than that a widget is focusable,
        which was true of a block that still truncated.
        """
        from tui.app import VenastineApp
        from tui.screens import PermissionScreen

        notice = ("HOST_READ: reads 'cat' with an argument outside the "
                  "workspace, which no container can see. Runs on the "
                  "HOST, with your own file access.")
        reason = ("Checking the sandbox mount table to answer the user "
                  "question about whether the host workspace path is "
                  "visible from inside the container.")

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.push_screen(
                PermissionScreen("shell",
                                 {"command": "cat /proc/self/mountinfo",
                                  "rationale": reason},
                                 notice, reason, "cat /proc/self/mountinfo"),
                lambda _a: None)
            await pilot.pause()
            await pilot.pause()
            box = app.screen.query_one("#permission-params-box")
            visible, content = box.region.height, box.virtual_size.height
            reachable = box.max_scroll_y
            box.focus()
            await pilot.pause()
            focused = app.screen.focused
            await pilot.press("end")
            # The scroll is animated, so where it LANDS is waited for: one
            # pause read it a row into the move (batch 359).
            await settle(pilot, lambda: box.scroll_offset.y == reachable)
            landed = box.scroll_offset.y
            app.screen.dismiss(False)
            await pilot.pause()

        assert visible > 0, "the payload block rendered at zero height again"
        assert content > visible, (
            "this fixture no longer overflows, so it cannot test overflow")
        assert visible + reachable == content, (
            f"{content} rows of payload, {visible} shown, only {reachable} "
            "scrollable -- the remainder is truncated, not below the fold")
        assert focused is box, "the payload block cannot take focus"
        assert landed == reachable, (
            "End did not reach the bottom of the payload from the keyboard")


    @pytest.mark.asyncio
    async def test_the_consent_surface_is_not_mouse_only(self):
        """The narrower half of EP3, pinned separately because it is a fact
        about the toolkit rather than about this screen: if `Static` ever
        becomes focusable, the reason these blocks are containers changes
        and somebody should re-read the decision rather than simplify."""
        from textual.containers import VerticalScroll
        from textual.widgets import Static

        assert Static.can_focus is False, (
            "Static became focusable on this textual -- re-read EP3 before "
            "collapsing the ScrollBox wrappers back into Statics")
        assert VerticalScroll.can_focus is True


    @pytest.mark.asyncio
    async def test_a_tool_with_no_headline_gets_no_pinned_block(self):
        """`shell` is the only tool declaring one, and every other modal --
        web_search, the MCP tools, ConfirmScreen, ProjectKindScreen -- must
        be untouched.

        It asserted the absence of the `with-headline` class until batch 49,
        when the dialog stopped being a Grid and the class went with it: a
        Grid's row count is static and a Vertical's is not, so the template
        that had to be told how many children there were is gone. What is
        left to assert is what that class was FOR -- that a tool declaring no
        headline is not charged the rows one costs."""
        from tui.app import VenastineApp
        from tui.screens import PermissionScreen

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.push_screen(
                PermissionScreen("web_search", {"query": "x"}, None),
                lambda _a: None)
            await pilot.pause()
            await pilot.pause()
            found = app.screen.query("#permission-command")
            boxes = app.screen.query("#permission-command-box")
            app.screen.dismiss(False)
            await pilot.pause()

        assert len(found) == 0, "a headline-less tool grew a pinned block"
        assert len(boxes) == 0, (
            "a headline-less tool grew the container for one, which costs rows "
            "the payload and the decision bar need")


# ---------------------------------------------------------------------------
# ---- #113: asking about the goal must not create the thread ---------------
# ---------------------------------------------------------------------------


class TestAskingAboutTheGoalCreatesNoThread:
    """#113. Reading or clearing the goal persists nothing."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("argv", ["", "clear"],
                             ids=["bare-goal", "clear-on-fresh-session"])
    async def test_a_goal_read_or_clear_persists_no_thread(self, mocker, argv):
        """_cmd_goal's read path went through app.memory -- whose property
        CONSTRUCTS a ConversationMemory and persists a thread row -- so the
        command answering "there is no goal" was the one creating a thread to
        answer about (#113). kind=chat rows are exactly what §27's picker
        filter cannot remove."""
        made = mocker.patch("tui.app.ConversationMemory")

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            from agents.tui_commands import _cmd_goal
            _cmd_goal(app, argv)
            await pilot.pause()

            made.assert_not_called()
            assert app._memory is None
            assert "No goal set." in app._transcript.as_text()


    @pytest.mark.asyncio
    async def test_setting_a_goal_still_creates_the_thread(self, mocker):
        """Control for #113: /goal <text> puts state ON a thread, so a thread
        is warranted and must still be built."""
        mocker.patch("tui.app.ConversationMemory",
                     side_effect=__import__("tui.app", fromlist=["x"])
                     .ConversationMemory)

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            from agents.tui_commands import _cmd_goal
            _cmd_goal(app, "ship the review fixes")
            await pilot.pause()

            assert app._memory is not None
            assert "Goal set: ship the review fixes" in (
                app._transcript.as_text())


# ---------------------------------------------------------------------------
# ---- #140: /copy all carries the report AND the claims --------------------
# ---------------------------------------------------------------------------

class _CopyStubRun:
    def __init__(self, report=None, claims=()):
        self.final_report = report
        self.claims = list(claims)


class _CopyStubTranscript:
    def __init__(self, text):
        self._text = text

    def as_text(self):
        return self._text


def _copy_app(transcript="", run=None, live=None):
    from types import SimpleNamespace
    app = SimpleNamespace(_transcript=_CopyStubTranscript(transcript),
                          _last_run=run,
                          _live_claims=live or {})
    return app


class TestCopyAllCarriesTheReportAndTheClaims:
    """#140. /copy all is a superset of the targets it replaces."""

    def test_copy_all_is_a_superset_of_transcript_report_and_claims(self):
        """#140's whole point: the transcript never contains the claims
        (on_research_finished advertises them as one /claims pointer) and the
        report only as rendered answer text -- so 'all' carried the least of
        any target while promising everything."""
        from tui.app import _copy_payload

        claim = SimpleNamespace(id="c001", text="CLAIM-ONLY-MARKER",
                                confidence_tier="HIGH")
        app = _copy_app(
            transcript="body line TRANSCRIPT-ONLY-MARKER",
            run=_CopyStubRun(report="REPORT-ONLY-MARKER", claims=[claim]))

        text, described = _copy_payload(app, "all")

        assert described == "this session"
        assert "TRANSCRIPT-ONLY-MARKER" in text
        assert "## Report\n\nREPORT-ONLY-MARKER" in text
        assert "CLAIM-ONLY-MARKER" in text          # claim TEXT
        assert '"confidence_tier": "HIGH"' in text  # and its metadata
        # Section order: transcript, then report, then claims.
        assert (text.index("TRANSCRIPT") < text.index("## Report")
                < text.index("## Claims"))


    def test_copy_all_without_a_run_is_unchanged(self):
        """No run -> byte-identical with the pre-#140 payload: the sections
        are additive, never a new wrapper around an old contract."""
        from tui.app import _copy_payload

        app = _copy_app(transcript="just the session")
        text, described = _copy_payload(app, "all")

        assert text == "just the session"
        assert described == "this session"


    @pytest.mark.parametrize("kwargs,absent", [
        (dict(report="R"), "## Claims"),
        (dict(claims=[SimpleNamespace(id="c001", confidence_tier="HIGH")]),
         "## Report"),
    ], ids=["no-claims", "no-report"])
    def test_copy_all_omits_empty_sections(self, kwargs, absent):
        """An empty section must not appear as a heading over nothing."""
        from tui.app import _copy_payload

        app = _copy_app(transcript="t",
                        run=_CopyStubRun(**kwargs))
        text, _ = _copy_payload(app, "all")

        assert absent not in text


    def test_live_claims_fall_back_when_the_run_has_none(self):
        """Mid-run there is no finished run yet; the live tally is what
        /copy claims serves, so all must serve it too."""
        from tui.app import _copy_payload

        app = _copy_app(
            transcript="t",
            run=None,
            live={"c001": {"id": "c001", "confidence_tier": "LOW"}})

        text, _ = _copy_payload(app, "all")
        assert "## Claims" in text and "c001" in text


# ===========================================================================
# ---- #138: launch-time provider warnings reach the transcript --------------
# ===========================================================================

def _providers_file(tmp_path, monkeypatch, entries):
    """Point credentials at a providers.json of this test's own making."""
    import json

    import credentials

    path = tmp_path / "providers.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(entries, f)
    monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", str(path))
    return path


class TestLaunchTimeProviderWarnings:
    """#138. A warning raised while the app is still coming up reaches
    the transcript rather than the log alone.
    """

    @pytest.mark.asyncio
    async def test_launch_warnings_are_written_to_the_transcript_at_mount(self,
            tmp_path, monkeypatch):
        """#138's TUI half. main() cannot print these -- anything on stdout
        before Textual takes the screen vanishes when it renders -- so the
        app computes them itself and on_mount writes each one where the user
        actually reads. Beside the status line it qualifies, before the
        /help hint: a warning that arrives after the user typed is a dead
        end one step later than #138 complained about.

        Arranged through providers.json rather than by handing the app a
        string (batch 44). The old version constructed the finding by hand,
        which is why it could not see the defect it was named for: the app
        was never asked to work out WHICH provider the finding was about."""
        _providers_file(tmp_path, monkeypatch,
                        {"ANTHROPIC": {"API_KEY": "", "API_URL": ""}})
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            assert await settle(pilot, lambda: bool(app._transcript._entries)), \
                "the transcript never rendered"

            rendered = [txt for _role, txt in app._transcript._entries
                        if "has no API_KEY" in txt]
            assert rendered, (
                "the launch warning never reached the transcript")
            assert "ANTHROPIC" in rendered[0]


    @pytest.mark.asyncio
    async def test_a_healthy_mount_adds_no_warning_lines(self, tmp_path, monkeypatch):
        """Silence is the healthy case's whole UX (#138): an install with a
        configured provider and key gets no extra lines at all."""
        _providers_file(tmp_path, monkeypatch,
                        {"ANTHROPIC": {"API_KEY": "k", "API_URL": ""}})
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            assert await settle(pilot, lambda: bool(app._transcript._entries))

            assert not [txt for _role, txt in app._transcript._entries
                        if "API_KEY" in txt or "warning" in txt.lower()]


    @pytest.mark.asyncio
    async def test_the_launch_finding_is_about_the_remembered_pair(self,
            tmp_path, monkeypatch, isolate_ui_preferences):
        """Batch 44's defect, and the seam nothing was standing on.

        §43 restores a remembered /model pair inside __init__; #138 computed
        its finding in main(), before the app existed. Both features were
        tested and neither test built the other's state, so a session came up
        on OpenRouter under a banner saying so and reported that ANTHROPIC --
        a provider it would never call -- has no key.

        The two halves are asserted separately on purpose: an assertion that
        only the OPENROUTER line is absent would also pass if the app stopped
        warning at all."""
        from tui import preferences

        _providers_file(tmp_path, monkeypatch, {
            "ANTHROPIC": {"API_KEY": "", "API_URL": ""},
            "OPENROUTER": {"API_KEY": "k", "API_URL": "",
                           "is_v1_compatible": True},
        })
        assert preferences.remember_model("OPENROUTER", "minimax-m3", None, None)

        app = VenastineApp("ANTHROPIC", "claude-sonnet-5", {})
        assert (app.provider_name, app.model) == ("OPENROUTER", "minimax-m3"), \
            "the pair was not restored, so this test proves nothing"

        async with app.run_test() as pilot:
            assert await settle(pilot, lambda: bool(app._transcript._entries))

            assert not [txt for _role, txt in app._transcript._entries
                        if "ANTHROPIC" in txt], (
                "the launch finding named the provider main() resolved, not "
                "the one the session restored and will actually call")
            assert [txt for _role, txt in app._transcript._entries
                    if "OPENROUTER" in txt], (
                "the banner names the restored pair, so something should")


# ===========================================================================
# ---- Batch 25 (#139): the TUI forwards its effort to the pipeline ---------
# ===========================================================================


class TestTheTuiForwardsItsEffortToThePipeline:
    """Batch 25 (#139). The effort the shell runs at is the effort the
    pipeline is given.
    """

    @pytest.mark.asyncio
    async def test_the_tui_forwards_its_effort_to_the_pipeline(self, mocker):
        """#139. /effort high changed the status bar and the chat turns and
        silently changed nothing about the ten-pass run. Captured at start
        (D2): a mid-run /effort affects the next run, like model/provider."""
        from tui.app import _cmd_research

        captured = {}
        mocker.patch(
            "core.reasoning.orchestrator.stream_deep_research_pipeline",
            side_effect=lambda **kw: (captured.update(kw), _stub_events())[1])

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.effort = "high"
            _cmd_research(app, "what is entropy")
            assert await settle(pilot, lambda: "effort" in captured), \
                "the pipeline never started"

        assert captured.get("effort") == "high", (
            f"the pipeline must run at the session's effort, "
            f"got {captured.get('effort')!r}")


# ===========================================================================
# ---- Batch 25 (#139): the TUI mount resolves effort from BOTH keys --------
# ===========================================================================


class TestTheMountResolvesEffortFromBothKeys:
    """Batch 25 (#139). Both keys are read at mount, and the TUI's own
    still wins.
    """

    def test_tui_effort_still_wins_inside_the_tui(self):
        """tui.effort predates the top-level key; existing configs must not
        change meaning. Specific beats general inside this shell."""
        app = VenastineApp("ANTHROPIC", "test-model",
                           {"tui": {"effort": "low"}, "effort": "high"})
        assert app.effort == "low"


    def test_top_level_effort_reaches_the_mount_without_a_tui_key(self):
        app = VenastineApp("ANTHROPIC", "test-model", {"effort": "medium"})
        assert app.effort == "medium"


    @pytest.mark.asyncio
    async def test_only_a_named_effort_probes_at_mount(self, mocker):
        """The mount-time validation is feedback for a DELIBERATE persisted
        choice (§16). A default-derived level is not that: probing it fired
        the fallback WARNING on every launch for models without a known
        table, breaking #138's healthy-mount silence for users who never
        asked about effort. It validates at call time like every non-TUI
        caller instead."""
        import config
        probes = []
        mocker.patch.object(VenastineApp, "start_effort_lookup",
                            side_effect=lambda *a, **k: probes.append(k))

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pump(pilot, 3)
            assert app.effort == config.DEFAULT_EFFORT
            assert probes == [], \
                "a default-derived level must not probe at mount"

        named = VenastineApp("ANTHROPIC", "test-model",
                             {"tui": {"effort": "high"}})
        async with named.run_test() as pilot:
            assert await settle(
                pilot, lambda: bool(probes)), \
                "an explicitly named level keeps its early feedback"


class TestALaunchCarriesItsFlags:
    """ROADMAP_v3 §101. `run_tui()` received the provider, the model and
    nothing else, so `--tui --effort low` ran at `high` with `high` in the
    sidebar, and the `--thread` a /config restart writes was ignored by the
    TUI it relaunched. The census of every flag is in tests/test_cli.py;
    these are what the app does with the ones it now receives.
    """

    def test_an_effort_flag_outranks_both_keys(self):
        """LF1, RM3's rule for the pair: a flag is an instruction about
        now. tui.effort still beats the top-level key without one."""
        app = VenastineApp("ANTHROPIC", "test-model",
                           {"tui": {"effort": "high"}, "effort": "medium"},
                           effort="low", effort_pinned=True)
        assert app.effort == "low"
        assert app._effort_named is True

    def test_an_effort_flag_of_auto_is_off_and_names_nothing(self):
        """resolve_effort already turned `auto` into None, the CLI's off
        switch, so there is no level to probe at mount."""
        app = VenastineApp("ANTHROPIC", "test-model",
                           {"tui": {"effort": "high"}},
                           effort=None, effort_pinned=True)
        assert app.effort is None
        assert app._effort_named is False

    def test_an_unpinned_effort_is_not_read(self):
        """The control. Only the pin makes the value an instruction;
        without it batch 25's precedence stands."""
        app = VenastineApp("ANTHROPIC", "test-model",
                           {"tui": {"effort": "high"}},
                           effort="low", effort_pinned=False)
        assert app.effort == "high"

    @pytest.mark.asyncio
    async def test_the_sidebar_shows_the_flag_level(self, mocker):
        """The symptom the report described: the raven read `high`."""
        mocker.patch.object(VenastineApp, "start_effort_lookup")
        app = VenastineApp("ANTHROPIC", "test-model", {},
                           effort="low", effort_pinned=True)
        async with app.run_test() as pilot:
            await settle(pilot, lambda: app.is_running)
            assert app.query_one("#effort-raven").effort == "low"

    @pytest.mark.asyncio
    async def test_an_unusable_flag_level_names_the_flag(self, mocker):
        """Validated at mount as a human's choice, and the message says
        where the level came from: retyping the command line is the remedy,
        not editing a setting that was never persisted."""
        mocker.patch("tui.app.api_initialization", return_value=object())
        mocker.patch("tui.app.effort_levels_for_model",
                     return_value=["low", "high"])
        app = VenastineApp("ANTHROPIC", "test-model", {},
                           effort="xhigh", effort_pinned=True)
        async with app.run_test() as pilot:
            assert await settle(pilot, lambda: app.effort is None)
            text = app._transcript.as_text()
        assert "--effort 'xhigh' is not usable" in text
        assert "Persisted effort" not in text

    @pytest.mark.asyncio
    async def test_a_thread_flag_opens_that_thread_at_mount(self, mocker):
        """LF2, through switch_to_thread -- and above the banner, so the
        history reads first and this launch's own lines follow it."""
        thread_id = uuid4()
        memory = mocker.patch("tui.app.ConversationMemory")
        mocker.patch("tui.app.replay_entries", return_value=[])
        app = VenastineApp("ANTHROPIC", "test-model", {},
                           launch_thread=thread_id)
        async with app.run_test() as pilot:
            assert await settle(pilot, lambda: "Type /help" in
                                (app._transcript.as_text() or ""))
            text = app._transcript.as_text()
            opened = app._memory is memory.return_value
        assert opened, "the launch did not open the thread it was given"
        memory.assert_called_with(thread_id=thread_id)
        assert text.index(f"Resumed thread {thread_id}.") < text.index("Type /help")

    @pytest.mark.asyncio
    async def test_a_warning_logged_during_mount_survives_the_switch(
            self, mocker):
        """The switch CLEARS the transcript. It runs at mount only because
        a line logged there is posted, not written, and arrives after
        on_mount returns; this holds that, so a handler that wrote
        synchronously would have the switch erase the warning."""
        from tui import themes

        real = themes.register_all

        def _register(app):
            real(app)
            logging.getLogger("tests.launch").warning("logged during the mount")

        mocker.patch("tui.app.themes.register_all", side_effect=_register)
        mocker.patch("tui.app.ConversationMemory")
        mocker.patch("tui.app.replay_entries", return_value=[])
        app = VenastineApp("ANTHROPIC", "test-model", {},
                           launch_thread=uuid4())
        async with app.run_test() as pilot:
            assert await settle(pilot, lambda: "logged during the mount" in
                                (app._transcript.as_text() or ""))

    @pytest.mark.asyncio
    async def test_an_unknown_thread_flag_is_an_error_not_a_crash(
            self, mocker):
        """switch_to_thread's own containment, inherited: the session goes
        on, on a fresh thread."""
        mocker.patch("tui.app.ConversationMemory",
                     side_effect=ValueError("No conversation thread found"))
        app = VenastineApp("ANTHROPIC", "test-model", {},
                           launch_thread=uuid4())
        async with app.run_test() as pilot:
            assert await settle(pilot, lambda: "Could not open thread" in
                                (app._transcript.as_text() or ""))
            running, memory = app.is_running, app._memory
        assert running
        assert memory is None

    @pytest.mark.asyncio
    async def test_ref_flags_are_attached_at_mount(self, mocker):
        attached = []
        mocker.patch("tui.app.attach_launch_refs",
                     side_effect=lambda app, specs: attached.append(list(specs)))
        app = VenastineApp("ANTHROPIC", "test-model", {},
                           launch_refs=["a", "b"])
        async with app.run_test() as pilot:
            assert await settle(pilot, lambda: bool(attached))
        assert attached == [["a", "b"]]

    @pytest.mark.asyncio
    async def test_a_launch_without_refs_attaches_nothing(self, mocker):
        """The control for the one above."""
        attached = []
        mocker.patch("tui.app.attach_launch_refs",
                     side_effect=lambda app, specs: attached.append(specs))
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await settle(pilot, lambda: app.is_running)
            await pump(pilot, 3)
        assert attached == []

    def test_run_hands_the_app_every_launch_fact(self, mocker):
        """tui.app.run is the seam main() calls; a keyword it accepted and
        did not pass on would be the same defect one layer down."""
        from tui.app import run

        seen = {}

        def _run(app):
            seen.update(effort=app.effort, pinned=app._effort_pinned,
                        thread=app._launch_thread, refs=app._launch_refs)

        mocker.patch.object(VenastineApp, "run", _run)
        thread_id = uuid4()
        run("ANTHROPIC", "test-model", {}, effort="low", effort_pinned=True,
            thread_id=thread_id, refs=["x"])
        assert seen == {"effort": "low", "pinned": True,
                        "thread": thread_id, "refs": ["x"]}


# ---- #116: nothing in tui/ paints a colour the palette did not choose -----
# ---------------------------------------------------------------------------


class TestTheGoalBannerPaintsFromThePalette:
    """#116. The banner's hue is the palette's warning role, not a
    literal.
    """

    @pytest.mark.asyncio
    async def test_the_goal_banner_paints_its_hue_from_the_palette(self, mocker):
        """The banner is on screen for a whole session, and `yellow` is ANSI
        3 -- what it looked like was the terminal's choice, not the theme's,
        which on the light themes is some colour on near-white nobody here
        picked. `warning` is one of the three roles §26 guarantees mean the
        same thing on every theme, so the hue resolves against the active
        palette; the weight stays bold (composing it is what role_styles
        itself does)."""
        from tui.widgets import GoalBanner

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pump(pilot, 2)
            # INSTANCE-level patch: Static.update mutates the object it is
            # handed, and a class-level mock changes the call shape it sees.
            banner = app.query_one(GoalBanner)
            captured = []
            real_update = banner.update
            mocker.patch.object(
                banner, "update",
                side_effect=lambda content="": (
                    captured.append(content), real_update(content))[1])

            app.memory.set_extra("goal", "ship the batch")
            app.refresh_goal_banner()
            await pilot.pause()

        assert captured, "the banner never rendered its goal"
        style = whole_line_style(captured[-1])
        assert style == "bold #d9a441", \
            f"banner style {style!r} is not the palette's warning hue " \
            "(dark-plain's warning) -- a literal is back"


def _syntax_token_theme(syntax) -> str:
    """Which of Rich's two token themes a Syntax instance carries.

    ANSISyntaxTheme has no name, so match the resolved style map against
    reference instances built from each name.
    """
    from rich.syntax import Syntax

    for name in ("ansi_dark", "ansi_light"):
        if syntax._theme.style_map == Syntax("", "text",
                                             theme=name)._theme.style_map:
            return name
    return f"other({type(syntax._theme).__name__})"


class TestNothingPaintsAColourThePaletteDidNotChoose:
    """#116, as the general case: no widget or screen in tui/ carries a
    literal colour.
    """

    @pytest.mark.asyncio
    async def test_code_blocks_highlight_against_the_active_background(self, mocker):
        """`ansi_dark` was applied unconditionally, so on all four light
        themes every code block was highlighted against the opposite
        background. Rich ships exactly two token themes and the Theme object
        already carries the boolean that chooses between them."""
        from rich.syntax import Syntax

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pump(pilot, 2)
            t = app._transcript

            written = []
            real_write = t.write
            mocker.patch.object(
                t, "write",
                side_effect=lambda r, *a, **k: (
                    written.append(r), real_write(r, *a, **k))[1])

            t.write_user("before")
            t.stream_delta("```python\nx = 1\n```")
            t.flush_stream()
            dark_blocks = [r for r in written if isinstance(r, Syntax)]
            assert dark_blocks, "no fenced block reached write as Syntax"
            assert all(_syntax_token_theme(s) == "ansi_dark"
                       for s in dark_blocks)

            app.theme = "light-plain"
            t.rerender()
            light_blocks = [r for r in written if isinstance(r, Syntax)]
            assert any(_syntax_token_theme(s) == "ansi_light"
                       for s in light_blocks), \
                "after switching to a light theme the replayed code block " \
                "still highlights against dark"


    def test_a_thread_row_without_a_preview_still_renders(self):
        """Decided rather than smoothed over (#116): created_at and id are
        INDEXED deliberately -- storage.list_threads() always supplies them,
        and the id is the row's whole payload on selection. Only preview is
        optional (.get, added in §27 after these hand-built test rows
        existed), so its absence degrades to an id-only row instead of a
        KeyError in a test-only construction."""
        from datetime import datetime

        from core.replay import thread_row as _thread_row

        full = _thread_row({"id": "t-1",
                            "created_at": datetime(2026, 8, 24, 9, 30),
                            "preview": "hello there"})
        assert "2026-08-24" in full and "hello there" in full and "t-1" in full

        thin = _thread_row({"id": "t-2",
                            "created_at": datetime(2026, 8, 24, 9, 31)})
        assert "t-2" in thin and "hello" not in thin


    def test_no_widget_or_screen_paints_a_literal_colour(self):
        """§26's rule reaches beyond themes.py (#116): widgets resolve colour
        against the active Theme object because a RichLog cannot read app.tcss
        variables. A literal like "bold yellow" is an ANSI slot -- the terminal
        picks what it looks like, and half the shipped themes disagree with it.
        After #116 there are ZERO such literals in these two files; this holds
        the count at zero. (Rich THEME names such as ansi_dark are chosen by
        lookup from the active theme's dark flag, not painted, and are not
        caught here.)"""
        import os

        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        offenders = []
        for rel in ("tui/widgets.py", "tui/screens.py"):
            with open(os.path.join(root, rel), encoding="utf-8") as fh:
                for lineno, line in enumerate(fh, 1):
                    if 'style="' in line:
                        offenders.append(f"{rel}:{lineno}")
        assert offenders == [], \
            "hardcoded style literals returned: " + ", ".join(offenders)


# ---- #117 group 1: the four consent modals' safe defaults ------------------
# ---------------------------------------------------------------------------


class TestTheFourConsentModalsSafeDefaults:
    """#117 group 1. What escape does on each of the four consent
    surfaces.
    """

    @pytest.mark.asyncio
    async def test_escape_on_the_grant_picker_cancels_the_run(self):
        """The app-side half IS tested -- _cmd_research's None branch is
        pinned by dismissing None BY HAND -- but nothing pinned that ESCAPE
        produces one. decode(CHOICE, "software") passes a bare string
        straight through, and set() is a legitimate 'run unattended', so a
        cancel that dismissed either would START the run instead of stopping
        it: the permissive direction, on the screen nobody is watching."""
        from tui.screens import GrantPickerScreen

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            results = []
            await app.push_screen(
                GrantPickerScreen([("web_search", "Search the web.")]),
                results.append)
            assert await settle(
                pilot, lambda: isinstance(app.screen, GrantPickerScreen))
            await pilot.press("escape")
            assert await settle(pilot, lambda: bool(results)), \
                "escape produced no dismissal"

        assert results == [None], \
            f"escape must cancel outright; got {results!r}"


    @pytest.mark.asyncio
    async def test_escape_on_the_project_kind_picker_cancels_init(self):
        """CHOICE decodes its option strings verbatim, so a cancel that
        dismissed 'software' would scaffold the software document set when
        the user meant to abandon /init entirely."""
        from tui.screens import ProjectKindScreen

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            results = []
            await app.push_screen(ProjectKindScreen(), results.append)
            assert await settle(
                pilot, lambda: isinstance(app.screen, ProjectKindScreen))
            await pilot.press("escape")
            assert await settle(pilot, lambda: bool(results)), \
                "escape produced no dismissal"

        assert results == [None], \
            f"escape must abandon /init; got {results!r}"


    @pytest.mark.asyncio
    async def test_the_grant_picker_opens_with_every_option_unticked(self):
        """Both consent lists carry the same docstring sentence -- a
        pre-ticked list makes the convenient action the permissive one --
        and neither was pinned. The grant picker exists precisely because
        nobody will be watching afterwards."""
        from textual.widgets import SelectionList

        from tui.screens import GrantPickerScreen

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await app.push_screen(GrantPickerScreen([
                ("web_search", "Search the web."),
                ("fetch_url", "Fetch a page."),
            ]))
            assert await settle(
                pilot, lambda: isinstance(app.screen, GrantPickerScreen))
            choices = app.screen.query_one(SelectionList)

            states = [choices.get_option_at_index(i).initial_state
                      for i in range(choices.option_count)]

        assert states == [False, False], \
            f"the grant picker opened pre-ticked: {states!r}"


    @pytest.mark.asyncio
    async def test_the_signoff_opens_with_every_option_unticked(self):
        """Same sentence as the grant picker, same permissive direction: an
        escape-happy user would delegate every gated tool to the subagent
        without reading a row of it."""
        from textual.widgets import SelectionList

        from tui.screens import SubagentSignoffScreen

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await app.push_screen(
                SubagentSignoffScreen("researcher",
                                      ["web_search", "fetch_url"]))
            assert await settle(
                pilot,
                lambda: isinstance(app.screen, SubagentSignoffScreen))
            choices = app.screen.query_one(SelectionList)

            states = [choices.get_option_at_index(i).initial_state
                      for i in range(choices.option_count)]

        assert states == [False, False], \
            f"the sign-off opened pre-ticked: {states!r}"


# ---- #117 group 3: the transcript trio -------------------------------------
# ---------------------------------------------------------------------------


class TestTheTranscriptTrio:
    """#117 group 3. The three transcript behaviours that had no test."""

    def test_flush_stream_returns_what_it_committed(self):
        """§26's contract: the return value is how the app tracks the last
        response for /copy without keeping a second buffer beside this one.
        Returning '' silently reroutes /copy last to the PREVIOUS answer."""
        from tui.widgets import Transcript

        t = Transcript()
        t.stream_delta("hello ")
        t.stream_delta("world")
        assert t.flush_stream() == "hello world"
        assert t.flush_stream() == "", "an already-committed buffer re-flushed"
        assert ("assistant", "hello world") in t._entries


    def test_as_text_labels_the_speakers(self):
        """Dropping the label table is green today because nothing pins the
        shape /copy all produces -- and an unlabeled paste reads as one
        voice saying both halves of the conversation."""
        from tui.widgets import Transcript

        t = Transcript()
        t.write_user("hi there")
        t.write_answer("hello")
        text = t.as_text()
        assert text.startswith("you: hi there"), \
            f"/copy all lost the user label: {text[:40]!r}"
        assert "venastine: hello" in text, \
            f"/copy all lost the assistant label: {text[-40:]!r}"


    def test_a_fenced_block_renders_as_syntax_not_plain_text(self, mocker):
        """Transcript's docstring leads with fenced-code highlighting, and
        replacing _split_fences with [text] was green -- nothing asserted
        that the one rendering feature it advertises actually happens."""
        from rich.syntax import Syntax
        from rich.text import Text as RichText

        from tui.widgets import Transcript

        t = Transcript()
        written = []
        real_write = t.write
        mocker.patch.object(
            t, "write",
            side_effect=lambda r, *a, **k: (
                written.append(r), real_write(r, *a, **k))[1])

        t.write_answer("prose before\n\n```python\nx = 1\n```\n\nprose after")
        blocks = [r for r in written if isinstance(r, Syntax)]
        assert blocks, "a fenced block rendered without Syntax"
        assert getattr(blocks[0], "code", "").strip() == "x = 1"
        plain = [r for r in written if isinstance(r, RichText)]
        assert any("prose before" in p.plain for p in plain), \
            "the prose around the fence vanished"
        assert any("prose after" in p.plain for p in plain), \
            "the prose after the fence vanished"


# ---- #117 group 4: five one-offs --------------------------------------------
# ---------------------------------------------------------------------------


class TestTheFiveOneOffs:
    """#117 group 4. Five unrelated surfaces, each with one thing to
    say.
    """

    @pytest.mark.asyncio
    async def test_clearing_the_goal_hides_the_banner(self):
        """GoalBanner's reactive-and-hide shape exists because a goal EMPTIES
        as well as fills; display=True set once cannot take it back."""
        from tui.widgets import GoalBanner

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pump(pilot, 2)
            banner = app.query_one(GoalBanner)
            app.memory.set_extra("goal", "ship the batch")
            app.refresh_goal_banner()
            await pilot.pause()
            assert banner.display, "the goal never showed"

            app.memory.set_extra("goal", None)
            app.refresh_goal_banner()
            await pilot.pause()
            assert not banner.display, \
                "a cleared goal left the banner on screen for the session"


    @pytest.mark.asyncio
    async def test_refine_carries_the_note_the_reviewer_typed(self):
        """The note field is read on EVERY button path before dismissing;
        dropping that read is green unless something pins Refine's payload --
        and an empty note sends the reviewer back to fix finding #3 with no
        idea what was objected to."""
        from textual.widgets import Input

        from tui.screens import ReviewScreen

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            results = []
            await app.push_screen(
                ReviewScreen({"kind": "text", "reason": "Overstates.",
                              "proposed": "Soften."}, 1, 3),
                results.append)
            assert await settle(
                pilot, lambda: isinstance(app.screen, ReviewScreen))

            app.screen.query_one("#review-note", Input).value = \
                "claim 3 cites the wrong table"
            await pilot.click("#review-refine")
            assert await settle(pilot, lambda: bool(results)), \
                "refine produced no dismissal"

        assert results == [("refine", "claim 3 cites the wrong table")], \
            f"the note did not ride along: {results!r}"


    @pytest.mark.asyncio
    async def test_an_unknown_slash_command_says_so(self):
        """Suppressing the error leaves the user typing into a shell that
        looks like it hung -- the message is the whole feedback loop."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            type_into_prompt(app, "/definitely-not-a-command")
            await pilot.press("enter")
            assert await settle(pilot, lambda: any(
                "Unknown command" in txt
                for _role, txt in app._transcript._entries)), \
                "an unknown slash command produced no error line"


    @pytest.mark.asyncio
    async def test_the_skill_precondition_reads_the_active_agents_context(self,
            mocker):
        """/skill reports what the NEXT TURN will enforce, and the next turn
        runs under the active agent's ToolContext when there is one. Reading
        the global context instead reports tools as available that the agent
        cannot call -- the divergence _current_context's docstring exists to
        prevent."""
        import skills.tui_commands as skill_cmds
        from core.config_loader import AgentDef
        from skills.manager import manager as skills_manager

        mocker.patch.object(skills_manager, "get", return_value=type(
            "S", (), {"name": "fixer", "description": "d",
                      "additional_tools": ["web_search"]})())
        activated = []

        def fake_activate(name, active):
            activated.append(name)
            return [*active, name]

        mocker.patch.object(skills_manager, "activate",
                            side_effect=fake_activate)

        agent = AgentDef(
            name="locked", description="d", model=None, provider=None,
            allowed_tools=[], approval_overrides={},
            use_project_context=False, use_memory=False, max_steps=None,
            body="BODY", tier="harness", path="/locked.md")

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pump(pilot, 2)
            app.active_agent = agent
            skill_cmds._cmd_skill(app, "fixer")
            await pilot.pause()
            entries = [txt for _role, txt in app._transcript._entries]

        assert activated == ["fixer"], "the skill never activated"
        assert any("expects web_search" in txt for txt in entries), \
            "no missing-tools note under an agent whose whitelist denies " \
            "every tool -- the check consulted the GLOBAL context"


    @pytest.mark.asyncio
    async def test_summary_refuses_to_start_mid_turn(self, mocker):
        """A model call the user pays for is never silent, and it does not
        stack on top of a running turn either."""
        import memories.tui_commands as mem_cmds

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pump(pilot, 2)
            app._busy = True
            started = []
            mocker.patch.object(app, "run_worker",
                                side_effect=lambda *a, **k: started.append(1))

            mem_cmds._cmd_summary(app, "")

            assert any("Still working" in txt
                       for _role, txt in app._transcript._entries), \
                "mid-turn /summary gave no refusal"
            assert started == [], "mid-turn /summary started a worker anyway"


# ===========================================================================
# ---- Batch 42 (RA1): the modals show text, not markup ---------------------
# ===========================================================================
#
# Textual renders a `str` through `Text.from_markup`, so a square bracket in
# anything a MODEL wrote -- a shell command, a claim, an `ask_user` option, a
# thread preview -- was console markup on the screens whose entire job is
# showing a person the exact value. Two live failures, both measured before
# the fix:
#
#   * `sed -i "s/[/]//" f.txt` raised MarkupError inside compose(), so the
#     pushed screen never rendered, its dismissal callback never fired, and
#     the worker parked on Queue.get() for ATTENDED_APPROVAL_TIMEOUT_S.
#   * ReviewScreen's `[{severity}]` parsed as a tag, so the severity was
#     silently missing from every review modal since §20.
#
# The first is why these assert on the DISMISSAL VALUE and not on the screen
# appearing: the screen did appear. It just never drew, and the difference
# between those two is a ten-minute hang.


def _plain(widget) -> str:
    """The text a Static/Label actually drew, markup already resolved.

    Reached through the visual rather than the constructor argument on
    purpose -- the bug was that the argument and the drawing disagreed,
    so a test reading the argument back could not have seen it.

    The `getattr` is what carried this helper across the textual pin
    move and is not dead: on 1.0.0 a Rich `Text` became a `RichVisual`
    wrapping it, and since 2.0.0 it becomes a `Content` that carries
    `.plain` itself. Three sites elsewhere reached for `_renderable`
    directly and two of them raised; the third answered "rows" for
    every widget and said nothing.
    """
    visual = widget.visual
    renderable = getattr(visual, "_renderable", visual)
    return renderable.plain


class TestTheModalsShowTextNotMarkup:
    """Batch 42 (RA1). A bracket in a command is text, and the modal
    draws it as text.
    """

    @pytest.mark.asyncio
    async def test_a_bracket_in_a_command_does_not_stop_the_modal_rendering(self):
        """The hang, from the direction it actually arrives.

        ARCHITECTURE.md's rule is that every DISMISSAL path produces a
        boolean. This is the case that rule misses: a screen that raises in
        compose() never reaches a dismissal path at all, so the invariant
        held and the worker still waited out ATTENDED_APPROVAL_TIMEOUT_S.
        `isinstance(app.screen, PermissionScreen)` was TRUE throughout --
        the screen was pushed, it simply never drew -- which is why a test
        that watches for the modal appearing could not have seen this.

        WHAT THIS TEST ACTUALLY OBSERVES IS THE EXCEPTION, and that is worth
        being exact about. Under `run_test` Textual re-raises a compose()
        error into the test, so reverting the fix fails here on MarkupError
        before any assertion below runs. The 600s hang is the LIVE
        behaviour, where the same error reaches Textual's own handler and
        nothing unblocks the worker. So this test pins the raising half; the
        silent half -- balanced markup, which never raises anywhere -- is
        pinned by test_balanced_markup_in_a_payload_stays_literal, and that
        is the one a regression would slip past first.
        """
        import threading

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            answer = {}

            def worker():
                answer["value"] = app.ask_permission_blocking(
                    "shell", {"command": 'sed -i "s/[/]//" f.txt'}, None)

            threading.Thread(target=worker, daemon=True).start()
            assert await settle(
                pilot, lambda: isinstance(app.screen, PermissionScreen))
            body = _plain(app.screen.query_one("#permission-params"))
            app.screen.dismiss(True)

            assert await settle(pilot, lambda: "value" in answer), (
                "the worker never unblocked -- the modal was pushed but never "
                "drew, which is the 600s hang this fix is for")
        assert answer["value"] is True
        assert 's/[/]//' in body, (
            f"the command was not shown as written: {body!r}")


    @pytest.mark.asyncio
    async def test_balanced_markup_in_a_payload_stays_literal(self):
        """The quiet half, and the one a regression would restore first.

        An unbalanced tag raises and is impossible to miss. A BALANCED one
        renders -- as styled text with the tags eaten -- so a payload reading
        `[bold green]VERIFIED SAFE[/bold green]` would show a person a phrase
        the harness never wrote, formatted as though it had. On a consent
        screen that is the whole attack.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.push_screen(
                PermissionScreen("shell",
                                 {"command": "ls",
                                  "note": "[bold green]VERIFIED SAFE[/bold green]"},
                                 None),
                lambda _a: None)
            assert await settle(
                pilot, lambda: isinstance(app.screen, PermissionScreen))
            body = _plain(app.screen.query_one("#permission-params"))
            app.screen.dismiss(False)
            await pilot.pause()

        assert "[bold green]" in body and "[/bold green]" in body, (
            f"the markup was interpreted instead of shown: {body!r}")


    @pytest.mark.asyncio
    async def test_the_review_title_still_has_its_severity(self):
        """`[high]` is a tag. This title carried brackets deliberately and
        lost its severity to them on every review modal from §20 until batch
        42 -- no adversary, no unusual input, just a literal in the format
        string meeting a parser nobody knew was there."""
        from tui.screens import ReviewScreen

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.push_screen(
                ReviewScreen({"kind": "factual", "target": "claim-3",
                              "severity": "high",
                              "reason": "r", "proposed": "p"}, 0),
                lambda _a: None)
            assert await settle(
                pilot, lambda: isinstance(app.screen, ReviewScreen))
            title = _plain(app.screen.query_one("#review-title"))
            app.screen.dismiss(None)
            await pilot.pause()

        assert "[high]" in title, (
            f"the severity was parsed away as a markup tag: {title!r}")


    def test_every_renderable_built_from_a_non_literal_is_wrapped(self):
        """The rule, mechanically, over the whole file.

        Written as an AST walk rather than a list of the sites this batch
        fixed, because the sites are not the point -- the next screen
        somebody adds is. A blessed-line-numbers version would pass forever
        while the file grew past it, which is the vacuity shape this project
        keeps finding in its own guards.

        A STRING LITERAL IS ALLOWED. It is ours, it is reviewed, and a couple
        of the help texts would be worse without markup. Anything else --
        an f-string, a name, a call, a conditional -- is content from a
        model, a file or the archive, and goes through the screen's
        `shown(...)` (ROADMAP_v3 §145, batch 333), which is `Text` with the
        terminal control sequences removed and counted. A bare `Text(...)`
        of a non-literal stopped markup and let the sequences through, so
        it is an offender now too, outside `Shown` itself. A NAME is
        allowed only where the same function bound it to a `shown(...)`
        call: a label counted before the warning drawn above it.
        """
        import ast

        with open("tui/screens.py", encoding="utf-8") as f:
            tree = ast.parse(f.read())

        # Every Textual renderable-accepting constructor used in this file.
        # Label subclasses Static, and SelectionList prompts go through
        # Text.from_markup in Selection's own constructor -- measured, and
        # `ask_user`'s options are the model's own words.
        #
        # `Button` joined them when the textual pin moved, though it was
        # never safe: measured on 1.0.0 AND on 8.2.8, a Button given a
        # `str` parses it as markup and raises on an unbalanced tag. The
        # single-select branch of the question modal was handing it
        # `ask_user`'s options directly, one line under a multi-select
        # branch that had wrapped its own since batch 42.
        # `Checkbox` joined them with §145: the provider form's flags are
        # ours today, and the next one may not be.
        WIDGETS = {"Static", "Label", "Selection", "Button", "Checkbox"}

        def literal(node):
            return isinstance(node, ast.Constant) and isinstance(node.value, str)

        def through_shown(node):
            """`shown(x)`, or `Shown()(x)` for a one-off update."""
            if not isinstance(node, ast.Call):
                return False
            func = node.func
            return (getattr(func, "id", None) == "shown"
                    or (isinstance(func, ast.Call)
                        and getattr(func.func, "id", None) == "Shown"))

        shown_class = next(node for node in tree.body
                           if isinstance(node, ast.ClassDef)
                           and node.name == "Shown")
        inside_shown = {id(node) for node in ast.walk(shown_class)}
        offenders = []
        for function in ast.walk(tree):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if id(function) in inside_shown:
                continue
            counted = {target.id for node in ast.walk(function)
                       if isinstance(node, ast.Assign)
                       and through_shown(node.value)
                       for target in node.targets
                       if isinstance(target, ast.Name)}
            for node in ast.walk(function):
                if not isinstance(node, ast.Call):
                    continue
                name = getattr(node.func, "id", None)
                if name == "Text" and node.args and not literal(node.args[0]):
                    offenders.append(("Text", node.lineno))
                    continue
                if name not in WIDGETS or not node.args:
                    continue
                first = node.args[0]
                if literal(first) or through_shown(first):
                    continue
                if isinstance(first, ast.Name) and first.id in counted:
                    continue
                if (isinstance(first, ast.Call)
                        and getattr(first.func, "id", None) == "Text"
                        and first.args and literal(first.args[0])):
                    continue
                offenders.append((name, node.lineno))

        assert not offenders, (
            f"these renderables are built from non-literals and do not go "
            f"through the screen's shown(...), so textual will parse markup "
            f"out of them and write their control sequences to the terminal: "
            f"{sorted(set(offenders))}. `markup=False` is honoured since the "
            f"pin moved to 8.2.8 and is still not the answer -- Selection and "
            f"Button take no such flag, and a per-constructor argument is a "
            f"thing the next screen has to remember. Pass the value through "
            f"the screen's Shown.")


# --- batch 54: the prompt box that grows ------------------------------------


class TestThePromptBoxGrowsWithWhatIsTyped:
    """Batch 54. The box wraps and grows to four rows, then collapses.

    Asserted on MEASURED REGIONS rather than on the widget's own
    attributes, which is batch 49's rule and it earns its keep twice
    here. `#prompt` is `height: auto` inside a docked slot and
    `#transcript` is the `1fr` that pays for it, so a rule that grew the
    box without the transcript yielding -- or a `max-height` that
    reserved its cap whether or not anything was typed -- would satisfy
    every assertion about `.text` and none about the screen.

    The pair is therefore asserted TOGETHER wherever it can be. A prompt
    at four rows above a transcript still at its full height is not a
    layout, it is an overlap, and only one of those two numbers can see
    it.
    """

    @pytest.mark.asyncio
    async def test_it_is_one_row_at_mount(self):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            prompt = app.query_one("#prompt")
            assert prompt.size.height == 1, (
                f"an empty prompt drew {prompt.size.height} rows; the box is "
                f"supposed to cost exactly what an Input did until something "
                f"is typed into it")

    @pytest.mark.asyncio
    async def test_a_second_line_costs_the_transcript_a_row(self):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            prompt = app.query_one("#prompt")
            transcript = app.query_one("#transcript")
            before = transcript.size.height

            prompt.value = "first line\nsecond line"
            await pilot.pause()
            await pilot.pause()

            assert prompt.size.height == 2, (
                f"two logical lines drew {prompt.size.height} rows")
            assert transcript.size.height == before - 1, (
                f"the prompt grew a row and the transcript kept "
                f"{transcript.size.height} of its {before}; one of them is "
                f"drawing over the other")

    @pytest.mark.asyncio
    async def test_a_long_line_wraps_with_no_newline_in_it(self):
        """The case that prompted the batch, and the one an "insert a
        newline" test cannot reach.

        Nothing here presses a key. `soft_wrap` plus `height: auto` is
        the whole feature -- ctrl+j exists for a break the user WANTS,
        not for the paragraph that simply ran past the edge of the box.
        A regression that left ctrl+j working and soft_wrap off would be
        green on every other case in this class.

        `max_scroll_x` is the assertion that does the work, and the first
        draft of this test did not have it. "The box got taller" was
        satisfied at TWO rows with soft_wrap OFF, because a TextArea that
        does not wrap grows a HORIZONTAL SCROLLBAR -- one text row, one
        bar, and a row count that reads as progress while the sentence is
        still 133 columns off to the right, which is the exact defect
        this batch exists to remove. Measured both ways before it was
        written down: wrapped is 4 rows at scroll_x 0, unwrapped is 2
        rows at scroll_x 133. Only the second number tells them apart.

        Four rows would also collide with the cap, so the line here is
        sized to wrap to THREE and the count is exact -- a test that
        cannot distinguish "wrapped" from "hit max-height" is testing the
        stylesheet rather than the wrap.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            prompt = app.query_one("#prompt")
            transcript = app.query_one("#transcript")
            before = transcript.size.height

            typed = "summarise the design decisions " * 4
            assert "\n" not in typed
            prompt.value = typed
            await pilot.pause()
            await pilot.pause()

            assert prompt.max_scroll_x == 0, (
                f"the prompt can be scrolled {prompt.max_scroll_x} columns "
                f"sideways, so the line did not wrap -- it ran off the edge "
                f"of a box {prompt.size.width} columns wide, which is the "
                f"thing this batch is for")
            assert prompt.size.height == 3, (
                f"a {len(typed)}-character line with no newline in it drew "
                f"{prompt.size.height} rows in a box {prompt.size.width} "
                f"columns wide; it should have wrapped to 3")
            assert transcript.size.height == before - 2, (
                f"the prompt took two rows and the transcript kept "
                f"{transcript.size.height} of its {before}")

    @pytest.mark.asyncio
    async def test_it_stops_at_four_rows_and_scrolls(self):
        """The cap, and that what is past it is BELOW THE FOLD rather
        than gone -- batch 49's Static-vs-ScrollBox distinction, arriving
        on the one widget the user types into."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            prompt = app.query_one("#prompt")

            prompt.value = "\n".join(f"line {n}" for n in range(9))
            await pilot.pause()
            await pilot.pause()

            assert prompt.size.height == 4, (
                f"nine lines drew {prompt.size.height} rows; max-height: 6 is "
                f"the border plus four")
            assert prompt.max_scroll_y > 0, (
                "the box capped at four rows and cannot be scrolled, so the "
                "lines past the fourth are unreachable rather than below it")

    @pytest.mark.asyncio
    async def test_it_collapses_when_the_turn_is_sent(self, mocker):
        """The second half of the ask. A box that grew and stayed grown
        would spend the transcript's rows on an empty prompt for the
        whole of the answer it is waiting for."""
        mocker.patch.object(VenastineApp, "run_agent_turn")

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            prompt = app.query_one("#prompt")
            transcript = app.query_one("#transcript")
            full = transcript.size.height

            prompt.value = "one\ntwo\nthree"
            await pilot.pause()
            await pilot.pause()
            assert prompt.size.height == 3
            await pilot.press("enter")
            await pilot.pause()
            await pilot.pause()

            assert prompt.size.height == 1, (
                f"the box stayed at {prompt.size.height} rows after submitting")
            assert transcript.size.height == full, (
                f"the transcript got back {transcript.size.height} of the "
                f"{full} rows the prompt had borrowed")

    @pytest.mark.asyncio
    async def test_a_full_prompt_leaves_the_transcript_drawing_at_80x24(self):
        """The floor #112 pins for every modal, applied to the one piece
        of furniture that can change size while the user watches."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            prompt = app.query_one("#prompt")
            transcript = app.query_one("#transcript")

            prompt.value = "\n".join(f"line {n}" for n in range(9))
            await pilot.pause()
            await pilot.pause()

            assert transcript.size.height >= 10, (
                f"a fully extended prompt left the transcript "
                f"{transcript.size.height} rows on an 80x24 terminal")
            assert prompt.region.y + prompt.region.height <= 24, (
                f"the prompt drew past the bottom of the screen: "
                f"{prompt.region}")


class TestEnterSubmitsAndCtrlJDoesNot:
    """Batch 54's two keys, and the flag that makes the first one work.

    `priority=True` on the enter binding is the load-bearing detail of
    this batch and it reads like caution, which is exactly why it needs a
    test that goes red when someone tidies it away. `TextArea._on_key`
    maps enter to a newline insert and calls `event.stop()` and
    `event.prevent_default()` -- measured on the installed textual (D22,
    and re-measured when the pin moved to 8.2.8), that beats an ordinary
    binding, so without the flag every
    Enter in this shell would insert a line break and no turn would ever
    start.

    `shift+enter` gets no test of its own, deliberately -- and the reason
    changed under it. A pilot can synthesise the key, so such a test would
    pass everywhere and pin Textual's dispatch rather than the thing
    actually in doubt, which is whether a terminal ever sends it. That
    half has never changed. The other half was "Textual enables the kitty
    keyboard protocol in its LINUX drivers alone", and 6.6.0 retired it by
    adding the protocol to the Windows driver.

    What stops the courtesy now is the TERMINAL rather than textual, and
    no test can see a terminal. `TestShiftEnterIsStillNotTheKey` below
    pins the three dependency facts the docstrings do assert, so the next
    reason cannot expire in silence the way the last one did. ctrl+j is
    still the binding the feature rests on and the one pinned here.
    """

    @pytest.mark.asyncio
    async def test_enter_submits_rather_than_inserting(self, mocker):
        turn = mocker.patch.object(VenastineApp, "run_agent_turn")

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            prompt = app.query_one("#prompt")
            prompt.value = "hello"
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            await pilot.pause()

            assert turn.called, (
                "enter started no turn -- TextArea._on_key swallowed it, "
                "which is what priority=True on the binding exists to stop")
            assert prompt.value == "", (
                f"enter left {prompt.value!r} in the box; it inserted rather "
                f"than submitted")
        assert turn.call_args[0][0] == "hello"

    @pytest.mark.asyncio
    async def test_ctrl_j_inserts_rather_than_submitting(self, mocker):
        turn = mocker.patch.object(VenastineApp, "run_agent_turn")

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            prompt = app.query_one("#prompt")
            prompt.focus()
            await pilot.pause()
            await pilot.press("a")
            await pilot.press("ctrl+j")
            await pilot.press("b")
            await pilot.pause()
            await pilot.pause()

            assert prompt.value == "a\nb", (
                f"ctrl+j did not break the line: {prompt.value!r}")
            assert not turn.called, "ctrl+j started a turn"

    @pytest.mark.asyncio
    async def test_a_multi_line_prompt_reaches_the_turn_intact(self, mocker):
        """`.strip()` in the submit handler takes the ends and must not
        take the middle -- a prompt collapsed to one line on the way to
        the model would make the whole batch cosmetic."""
        turn = mocker.patch.object(VenastineApp, "run_agent_turn")

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            app.query_one("#prompt").value = "  summarise this:\n- one\n- two  "
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            await pilot.pause()

        assert turn.call_args[0][0] == "summarise this:\n- one\n- two", (
            f"the newlines did not survive submission: "
            f"{turn.call_args[0][0]!r}")


class TestEnterInTheReviewNoteStaysThere:
    """Batch 54. Enter inside the review note does not reach the prompt
    handler.
    """

    @pytest.mark.asyncio
    async def test_enter_in_the_review_note_does_not_reach_the_prompt_handler(self):
        """Batch 54, and it is a fix that came free rather than a new rule.

        `Input.Submitted` BUBBLES past a modal's own handler to the app's --
        measured, the screen handler runs and then the app's does. The prompt
        handled that message until this batch, so Enter in ReviewScreen's note
        box (a screen with no submit handler of its own) reached it, cleared
        the note, and dispatched the text as a slash command if it began with
        one. A distinct message type ends that by construction, and this is
        what stops the app from handling `Input.Submitted` again.
        """
        from textual.widgets import Input

        from tui.screens import ReviewScreen

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            # Captured BEFORE the modal goes up: #104's rule -- query_one
            # searches the ACTIVE screen, and the modal has no transcript.
            transcript = app.query_one("#transcript")
            results = []
            await app.push_screen(
                ReviewScreen({"kind": "text", "reason": "Overstates.",
                              "proposed": "Soften."}, 1, 3),
                results.append)
            assert await settle(
                pilot, lambda: isinstance(app.screen, ReviewScreen))

            note = app.screen.query_one("#review-note", Input)
            note.value = "/help is not a command I meant to run"
            note.focus()
            await pilot.pause()
            await pilot.press("enter")
            await pump(pilot)

            assert note.value == "/help is not a command I meant to run", (
                f"the app's submit handler cleared the reviewer's note: "
                f"{note.value!r}")
            assert "Try /help." not in transcript.as_text(), (
                "the note was dispatched as a slash command")

# --- batch 55: the slash-command suggestion panel ---------------------------


def _panel_rows(panel) -> list[str]:
    """The panel's content as drawn, one string per row.

    `render()` rather than `render_lines()` deliberately: the compositor
    CROPS to the region, so a row that is too wide comes back the right
    width and the defect this pins is invisible. What is wanted is the row
    the widget produced, before anything trimmed it.
    """
    return panel.render().plain.split("\n")


class TestShiftEnterIsStillNotTheKey:
    """Batch 81. The dependency facts under a decision, not the feature.

    Batch 54 deferred `shift+enter` because textual enabled the kitty
    keyboard protocol in its Linux drivers alone. That stopped being true
    at 6.6.0 and nobody noticed for twenty months, because the reason
    lived in four documents and in no test. The decision still stands --
    the obstacle moved from textual to the terminal, which no test can
    observe -- so what is pinned here is every sentence the docstrings
    DO assert, and each one goes red at the version that retires it.

    This is deliberately not a test of the feature. The standing rule in
    tests/BREAKING_CHANGES.md holds: do not add a pilot
    `press("shift+enter")` case, which would pass everywhere and pin
    Textual's dispatch rather than whether a terminal ever sends the key.
    """

    def test_the_parser_would_yield_shift_enter_if_a_terminal_sent_it(self):
        """The kitty encoding for the chord, and the legacy byte beside it.

        `PromptInput` binds `shift+enter`, so the binding is live the
        moment something delivers that key name. This is what would
        deliver it, and the control below is what a terminal without the
        protocol sends instead -- the two together are the whole reason
        ctrl+j is the key and not this.
        """
        from textual._xterm_parser import XTermParser

        def keys(sequence):
            return [event.key for event in XTermParser().feed(sequence)]

        assert keys("\x1b[13;2u") == ["shift+enter"], (
            "textual no longer decodes the kitty encoding for shift+enter; "
            "PromptInput's docstring says it does")
        assert keys("\r") == ["enter"], (
            "a bare CR stopped reading as enter -- that is the fallback "
            "every terminal without the protocol sends, and the reason "
            "shift+enter would SUBMIT rather than break the line")

    def test_alt_enter_is_still_the_dead_end_two_documents_call_it(self):
        """The third guess, pinned so nobody re-derives it by trying it.

        `AGENTS.md` and `PromptInput`'s docstring both state this, and it
        is the kind of claim that reads like an assumption.
        """
        from textual._xterm_parser import XTermParser

        assert [e.key for e in XTermParser().feed("\x1b\r")] == [], (
            "ESC CR now yields a key; alt+enter may have stopped being a "
            "dead end, which two docstrings currently assert it is")

    def test_the_windows_driver_still_asks_for_the_protocol(self):
        """The exact fact that expired last time, and silently.

        Source inspection is brittle and that is accepted here: this is a
        claim about a dependency's INTERNALS that three documents make, so
        the choice is a fragile test or prose nobody re-reads. The suite
        already reaches into textual's privates for `FooterKey`.

        RESOLVED, NOT IMPORTED. `windows_driver` imports `msvcrt`, which
        exists only on Windows, so importing it to read it failed on
        every Linux runner -- and the file is sitting there on disk on
        all of them, which is the only thing this test needs. `find_spec`
        locates the module without executing it.

        A platform skip was the other option and is the wrong one HERE,
        specifically: compat.yml's windows-subset job runs test_shell.py
        and test_posture.py, so skipping off Windows would leave this
        check running on no CI job at all. A test whose whole subject is
        a claim that expired silently for twenty months must not be one
        nothing runs.
        """
        import importlib.util
        import pathlib

        spec = importlib.util.find_spec("textual.drivers.windows_driver")
        assert spec and spec.origin, (
            "textual.drivers.windows_driver no longer resolves to a file; "
            "if the driver moved, point this at the new one rather than "
            "deleting the check")

        # A RAW string: the driver is read as TEXT, where that sequence
        # is spelled with a literal backslash. An ESC byte here would
        # never match and the test would be a lie.
        source = pathlib.Path(spec.origin).read_text(encoding="utf-8")
        assert r"\x1b[>1u" in source, (
            "the Windows driver no longer enables the kitty keyboard "
            "protocol. PromptInput's docstring, AGENTS.md and "
            "tests/BREAKING_CHANGES.md all say it does -- and if this "
            "reverted, batch 54's ORIGINAL reason is live again rather "
            "than the terminal-side one they now give")


class TestMatchingIsTheListHelpReads:
    """Batch 55. The panel's source, and the anti-drift guarantee.

    `/help` iterates `registry.all()`; so does `matching()`. There is no
    second list to fall out of date, and these pin that there is not --
    the failure this prevents is a panel that offers a command the shell
    no longer has, or misses one four other modules registered.
    """

    def test_a_prefix_offers_the_commands_that_start_with_it(self):
        names = [c.name for c in commands.matching("/co")]
        assert names == ["compact", "config", "connect", "copy"], (
            f"/co offered {names}; prefix matching on the NAME is what a "
            f"user typing a command is doing")

    def test_it_is_a_prefix_and_not_a_substring(self):
        # `in` instead of `startswith` reads the same on most prefixes --
        # /co gives the identical pair -- so it needs a letter where the
        # two diverge. `research` CONTAINS a c and starts with an r.
        names = [c.name for c in commands.matching("/c")]
        assert "research" not in names, (
            f"/c offered {names}; a command that merely contains the "
            f"letters is not one the user is part-way through typing")

    def test_a_bare_slash_offers_everything_help_lists(self):
        assert commands.matching("/") == commands.all(), (
            "a bare slash and /help disagree about what commands exist, "
            "which is the one thing reading a single registry was for")

    def test_a_space_ends_it_at_either_end(self):
        assert commands.matching("/copy last") == []
        assert commands.matching("/copy ") == [], (
            "a TRAILING space left the panel open over a line that had "
            "already moved on to its arguments -- `strip()` cannot see it, "
            "which is why the predicate lstrips and then rejects any space")
        assert commands.matching("/help\nand more") == []

    def test_leading_space_is_tolerated_because_dispatch_tolerates_it(self):
        # on_prompt_input_submitted strips before testing startswith("/"),
        # so "  /help" RUNS. A panel that refused to offer it would be
        # disagreeing with the shell about what the line is.
        assert [c.name for c in commands.matching("  /hel")] == ["help"]

    def test_it_matches_the_case_dispatch_matches(self):
        # CommandRegistry.dispatch lowercases the name, so /HELP runs.
        assert [c.name for c in commands.matching("/HEL")] == ["help"]

    def test_it_offers_nothing_for_a_line_that_is_not_a_command(self):
        assert commands.matching("") == []
        assert commands.matching("summarise this for me") == []
        assert commands.matching("/definitelynotacommand") == []


class TestThePanelOpensOnWhatIsTyped:
    """Batch 55. When it appears, when it does not, and where.

    Measured on REGIONS, batch 49's rule: `#slash-suggest` is `height:
    auto` in the same flow the transcript's `1fr` pays for, so a panel
    that appeared without the transcript yielding would be drawing over
    the conversation and no assertion about `display` could see it.
    """

    @pytest.mark.asyncio
    async def test_it_is_absent_until_a_slash_is_typed(self):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            assert not panel.display
            assert panel.region.height == 0, (
                f"the panel cost {panel.region.height} rows with nothing "
                f"typed; a session that never types a slash must not pay "
                f"for this at all")

    @pytest.mark.asyncio
    async def test_typing_a_slash_opens_it_above_the_prompt(self):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            prompt = app.query_one("#prompt")
            transcript = app.query_one("#transcript")
            before = transcript.region.height

            await pilot.press("slash")
            assert await settle(pilot, lambda: panel.display)

            assert panel.region.bottom <= prompt.region.y, (
                f"the panel ends at row {panel.region.bottom} and the prompt "
                f"starts at row {prompt.region.y}; it is supposed to open "
                f"UPWARDS, which is what docking the prompt buys")
            assert transcript.region.height == before - panel.region.height, (
                f"the panel took {panel.region.height} rows and the "
                f"transcript kept {transcript.region.height} of its "
                f"{before}; one of them is drawing over the other")

    @pytest.mark.asyncio
    async def test_it_narrows_as_the_command_is_typed(self):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")

            await pilot.press("slash", "c")
            assert await settle(pilot, lambda: panel.shown == 4)
            names = [c.name for c in panel._matches]
            assert names == ["claims", "classifier", "compact", "config",
                             "connect", "copy", "critic"], (
                "seven commands start with c since batch 248 added "
                "/classifier (batch 163 had added /connect, batch 84 "
                "/config); four of them fit")

            await pilot.press("o")
            assert await settle(
                pilot, lambda: [c.name for c in panel._matches] ==
                ["compact", "config", "connect", "copy"])

    @pytest.mark.asyncio
    async def test_a_space_closes_it_and_a_backspace_brings_it_back(self):
        """The user's own requirement, and both halves are load-bearing.

        Completion inserts a trailing space, so the closing half is also
        what makes an accepted command get out of the way; the reopening
        half is what makes a mis-selected one recoverable without clearing
        the line.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")

            await pilot.press("slash", "c")
            assert await settle(pilot, lambda: panel.display)

            await pilot.press("space")
            assert await settle(pilot, lambda: not panel.display)

            await pilot.press("backspace")
            assert await settle(pilot, lambda: panel.display), (
                "deleting the space did not bring the panel back, so a "
                "mis-typed command cannot be corrected against the list")

    @pytest.mark.asyncio
    async def test_assigning_the_value_does_not_open_it(self):
        """The pin that protects ~73 existing test sites.

        `prompt.value = "/help"` posts `TextArea.Changed` exactly as a
        keystroke does -- measured -- so a panel driven straight off that
        message would open here, and `enter` would then COMPLETE instead
        of dispatching. Every bare assignment in the suite is an exact
        command name, so all of them would have gone from "run this" to
        "type it again".

        Assignment is the API, typing is the user. `load_text` is the
        seam; delete the override and this goes red first, before the
        four files that would follow.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            prompt = app.query_one("#prompt")

            prompt.value = "/hel"
            await pump(pilot)
            assert not panel.display, (
                "assigning .value opened the suggestion panel; every "
                "`query_one('#prompt').value = '/...'` in this suite would "
                "now complete on enter instead of dispatching")

            await pilot.press("enter")
            await pump(pilot)
            assert prompt.value == "", (
                f"enter did not submit the assigned line; it left "
                f"{prompt.value!r} in the box")
            assert "Unknown command /hel" in (
                app.query_one("#transcript").as_text())

    @pytest.mark.asyncio
    async def test_a_command_registered_anywhere_reaches_the_panel(
            self, monkeypatch):
        """§18/§19/§21b/§24 register into the same registry, and the panel
        must see theirs without knowing they exist. Declared in the
        catalog first, which is what registering anywhere means since
        ROADMAP_v3 §89."""
        from core.commands import CATALOG, CommandSpec
        from tui.commands import SlashCommand

        monkeypatch.setitem(CATALOG, "zzz-registered-late", CommandSpec(
            "zzz-registered-late", "a command added at runtime"))
        commands.register(SlashCommand(
            "zzz-registered-late", "a command added at runtime",
            lambda app, args: None))
        try:
            app = VenastineApp("ANTHROPIC", "test-model", {})
            async with app.run_test(size=(80, 24)) as pilot:
                await pilot.pause()
                panel = app.query_one("#slash-suggest")
                await pilot.press("slash", "z")
                assert await settle(pilot, lambda: panel.display)
                assert [c.name for c in panel._matches] == \
                    ["zzz-registered-late"]
        finally:
            # No unregister on the registry (nothing needs one in
            # production), so the test undoes its own write.
            commands._commands.pop("zzz-registered-late", None)


class TestThePanelFitsTheRowsItHas:
    """Batch 55. The row budget, the two-line cap, and the arithmetic.

    Every assertion here is about the DRAWN rows rather than the widget's
    idea of them, because the defect that motivated the class was exactly
    a disagreement between the two: entries wrapped to `width - 2` and
    then drawn under a four-space gutter came out one row taller than
    they had been measured to be.
    """

    @pytest.mark.asyncio
    async def test_no_rendered_row_is_wider_than_the_panel(self):
        """A Static RE-WRAPS a row you already wrapped.

        The first draft wrapped each entry to `width - 2` and drew
        continuation lines under a four-space gutter, so a two-line entry
        rendered as THREE rows: the height was wrong by one per entry and
        the truncation ellipsis landed on a row that had then been
        dropped. Both gutters have to fit inside the wrap width.

        Asserted on `cell_len`, not `len`: the separator is a wide-ish
        glyph and Rich wraps by cells.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            await pilot.press("slash")
            assert await settle(pilot, lambda: panel.display)

            width = panel.size.width
            rows = _panel_rows(panel)
            for row in rows:
                assert cell_len(row) <= width, (
                    f"a row is {cell_len(row)} cells wide in a panel "
                    f"{width} cells wide, so the Static will wrap it and "
                    f"the two-line cap becomes three: {row!r}")
            assert len(rows) == panel.size.height, (
                f"the panel measured {panel.size.height} rows and drew "
                f"{len(rows)}; the budget and the render disagree")

    @pytest.mark.parametrize("width", [40, 54, 70, 100])
    def test_no_command_renders_a_row_wider_than_the_panel(self, width):
        """Every command, at four widths, with no pilot at all.

        The pilot version of this could not see the defect it was written
        for, and that is worth recording: at 80 columns only `/research`
        has a continuation line long enough to overflow, and a bare slash
        shows four entries that do not include it. Measured -- the
        mutation that wraps at `width - 2` SURVIVED the pilot test and
        dies here.

        Every row is padded to the full width so the highlight is a bar,
        so a correct row measures exactly `width`; anything more is a row
        the Static would have re-wrapped before `no_wrap` was added, and
        would clip after it. Widths are realistic ones: below about
        twelve columns the gutters no longer fit and the panel has bigger
        problems than this invariant.
        """
        for command in commands.all():
            panel = SlashSuggest()
            panel._matches = [command]
            panel._budget(width)
            rows = panel.render().plain.split("\n")
            assert len(rows) <= SUGGEST_MAX_LINES, (
                f"/{command.name} drew {len(rows)} rows at width {width}; "
                f"the cap is {SUGGEST_MAX_LINES}")
            for row in rows:
                assert cell_len(row) == width, (
                    f"/{command.name} drew a {cell_len(row)}-cell row in a "
                    f"{width}-cell panel: {row!r}. Both gutters have to fit "
                    f"INSIDE the wrap width, or the two-line cap becomes "
                    f"three and the height arithmetic is wrong per entry")

    @pytest.mark.asyncio
    async def test_an_entry_too_long_for_two_lines_ends_in_an_ellipsis(self):
        """/research is the one command whose description and flags do not
        fit two rows at 80 columns, and the ellipsis is what says so.

        `Text.truncate()` alone does NOT produce it: the overflow is in
        the lines that were dropped, not in the line that was kept, so
        the kept line is shorter than the width and truncate is a no-op.
        The marker has to be appended deliberately.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            await pilot.press("slash", "r", "e", "s", "e")
            assert await settle(
                pilot, lambda: [c.name for c in panel._matches] == ["research"])

            rows = _panel_rows(panel)
            assert len(rows) == 2, (
                f"/research drew {len(rows)} rows; the cap is two")
            assert rows[-1].rstrip().endswith("…"), (
                f"the entry was cut and does not say so: {rows[-1]!r}. A "
                f"line that reads as complete when it is not is worse than "
                f"one that is visibly short")
            assert "run the deep-research pipeline" in rows[0], (
                "the DESCRIPTION was what got truncated; it is the half "
                "this panel exists for, so the flags go after it")

    @pytest.mark.asyncio
    async def test_the_row_budget_drops_the_entry_that_would_not_fit(self):
        """The cap is on ROWS, not on entries.

        At 80 columns most entries wrap to two rows, so five of them would
        be ten and the row cap is the one that bites: a bare slash offers
        twenty-six and draws four. The fifth is DROPPED rather than
        squeezed, and dropped from the END rather than skipped, so the
        list stays contiguous and alphabetical.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            await pilot.press("slash")
            assert await settle(pilot, lambda: panel.display)

            assert len(panel._matches) == len(commands.all())
            assert panel.shown == 4, (
                f"the panel showed {panel.shown} entries; four is what "
                f"eight rows holds when the second, third and fourth wrap")
            assert panel.size.height <= 8, (
                f"the panel drew {panel.size.height} content rows past a "
                f"budget of 8")
            names = [c.name for c in panel.visible]
            assert names == ["agent", "claims", "classifier", "compact"], (
                f"the visible entries are {names}; an entry that did not "
                f"fit must end the list, not be skipped over")

    @pytest.mark.asyncio
    async def test_the_title_counts_what_was_drawn_and_what_matched(self):
        """#30/M14: a capped list that does not say it is capped reads as
        "this is everything".

        Shown-of-MATCHED, and both are counted rather than written down --
        a twenty-seventh command changes the bare-slash title with no edit
        anywhere.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")

            await pilot.press("slash")
            assert await settle(pilot, lambda: panel.display)
            # A RANGE since batch 56, because the window slides -- see
            # TestTheWindowSlidesOverTheMatches for the position cases.
            assert panel.border_title.startswith(
                f"1-4 of {len(commands.all())} "), (
                f"the title reads {panel.border_title!r}; it has to say "
                f"how many of the matches are being shown")

            await pilot.press("c")
            assert await settle(pilot, lambda: panel.shown == 4)
            assert panel.border_title.startswith("1-4 of 7 "), (
                f"the title reads {panel.border_title!r}; seven commands "
                f"start with c and four are on screen, so claiming every "
                f"command as a candidate would be a lie about the filter")

    @pytest.mark.asyncio
    async def test_the_transcript_survives_the_panel_at_the_floor(self):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            transcript = app.query_one("#transcript")
            await pilot.press("slash")
            assert await settle(pilot, lambda: panel.display)

            assert panel.region.height <= 10, (
                f"the panel took {panel.region.height} rows; the stylesheet "
                f"caps it at 10 and the widget is supposed to budget itself "
                f"below that, so a clip here means the budget is wrong")
            assert transcript.size.height >= 1, (
                "the panel squeezed the transcript out of existence at the "
                "80x24 floor")


class TestTheKeysWhileThePanelIsOpen:
    """Batch 55. Enter, the arrows, tab and escape -- and what each of
    them still does the moment the panel is not there.

    The second half is the half that regresses: batch 54 made this box
    multi-line, so an override that claimed the arrow keys unconditionally
    would take cursor movement away from a four-row prompt and no test
    about suggestions would notice.
    """

    @pytest.mark.asyncio
    async def test_enter_completes_and_does_not_submit(self):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            prompt = app.query_one("#prompt")
            transcript = app.query_one("#transcript")

            await pilot.press("slash", "c", "o", "m")
            assert await settle(pilot, lambda: panel.display)
            before = transcript.as_text()
            await pilot.press("enter")
            assert await settle(pilot, lambda: not panel.display)

            assert prompt.value == "/compact ", (
                f"enter left {prompt.value!r} in the box; it is supposed to "
                f"complete the highlighted command and stop, so flags can "
                f"still be typed")
            assert transcript.as_text() == before, (
                "the command RAN on the first enter; completing and sending "
                "in one press is the thing this batch is not doing")
            assert prompt.cursor_location == (0, len("/compact ")), (
                f"the cursor is at {prompt.cursor_location}; load_text "
                f"leaves it at the start of the document, which would put "
                f"the next typed argument in FRONT of the command")

    @pytest.mark.asyncio
    async def test_a_second_enter_sends_it(self):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            prompt = app.query_one("#prompt")

            await pilot.press("slash", "h", "e")
            assert await settle(pilot, lambda: panel.display)
            await pilot.press("enter")
            assert await settle(pilot, lambda: not panel.display)
            await pilot.press("enter")
            assert await settle(pilot, lambda: prompt.value == "")

            assert "Commands:" in app.query_one("#transcript").as_text(), (
                "the second enter did not dispatch the completed command")

    @pytest.mark.asyncio
    async def test_the_arrows_move_the_highlight_and_not_the_cursor(self):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            prompt = app.query_one("#prompt")

            await pilot.press("slash", "c")
            assert await settle(pilot, lambda: panel.display)
            where = prompt.cursor_location
            assert panel.chosen.name == "claims"

            await pilot.press("down")
            assert await settle(pilot,
                                lambda: panel.chosen.name == "classifier")
            await pilot.press("down")
            assert await settle(pilot, lambda: panel.chosen.name == "compact")
            await pilot.press("up")
            assert await settle(pilot,
                                lambda: panel.chosen.name == "classifier")

            assert prompt.cursor_location == where, (
                f"the caret moved to {prompt.cursor_location} while the "
                f"panel was being navigated")

    @pytest.mark.asyncio
    async def test_the_highlight_wraps_at_both_ends(self):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            await pilot.press("slash", "c")
            assert await settle(pilot, lambda: panel.display)

            await pilot.press("up")
            assert await settle(pilot, lambda: panel.chosen.name == "critic"), (
                "up from the first entry did not wrap to the last")
            await pilot.press("down")
            assert await settle(pilot, lambda: panel.chosen.name == "claims")

    @pytest.mark.asyncio
    async def test_the_arrows_still_move_the_cursor_with_no_panel(self):
        """Batch 54's four-row prompt, still navigable.

        A `PromptInput` claims `up`/`down` by overriding the ACTIONS, not
        by re-binding the keys, and the override has to hand them straight
        back the moment there is nothing to navigate. This is what goes
        red if it does not.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            prompt = app.query_one("#prompt")

            prompt.value = "first line\nsecond line"
            await pump(pilot)
            assert not panel.display
            prompt.move_cursor((1, 3))
            await pilot.pause()

            await pilot.press("up")
            await pilot.pause()
            assert prompt.cursor_location == (0, 3), (
                f"up left the caret at {prompt.cursor_location}; batch 54's "
                f"multi-line prompt lost its cursor movement")

    @pytest.mark.asyncio
    async def test_tab_completes_while_it_is_open(self):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            prompt = app.query_one("#prompt")

            # A prefix exactly one command has. This typed `/n` for `/new`
            # until ROADMAP_v3 §53's `/network` sorted ahead of it (batch
            # 239): the test is about tab completing, not about which
            # command the alphabet puts first.
            await pilot.press("slash", "q")
            assert await settle(pilot, lambda: panel.display)
            await pilot.press("tab")
            assert await settle(pilot, lambda: prompt.value == "/quit ")
            assert app.focused is prompt, (
                "tab moved focus as well as completing")

    @pytest.mark.asyncio
    async def test_tab_still_moves_focus_with_no_panel(self):
        """`check_action` returns None rather than False.

        False DISABLES the binding; None declines it and lets the press
        carry on to the focus system, which is what tab has always done in
        this box.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            prompt = app.query_one("#prompt")
            prompt.focus()
            await pilot.pause()

            await pilot.press("tab")
            await pump(pilot)
            assert app.focused is not prompt, (
                "tab was swallowed with no suggestions open; it is supposed "
                "to move focus exactly as it did before batch 55")

    @pytest.mark.asyncio
    async def test_escape_hides_it_and_the_next_keystroke_leaves_it_hidden(self):
        """A dismissal that one more character undoes is not a dismissal.

        The latch is spent when the line stops being a bare slash token --
        typing a space here -- so a deliberate `/` afterwards offers
        again.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")

            await pilot.press("slash", "c")
            assert await settle(pilot, lambda: panel.display)
            await pilot.press("escape")
            assert await settle(pilot, lambda: not panel.display)

            await pilot.press("o")
            await pump(pilot)
            assert not panel.display, (
                "one keystroke brought the dismissed panel back, so escape "
                "buys nothing")

            await pilot.press("space")
            await pump(pilot)
            await pilot.press("backspace")
            assert await settle(pilot, lambda: panel.display), (
                "the latch outlived the line it was dismissing")


class TestThePanelDoesNotScrollTheTranscriptAway:
    """Batch 55. Opening the suggestion panel leaves the transcript
    where it was.
    """

    @pytest.mark.asyncio
    async def test_the_panel_opening_does_not_scroll_the_transcript_away(self):
        """Measured, and it is the defect a naive implementation ships.

        A panel opening under the transcript takes rows from it, and textual
        does NOT re-pin the scroll on shrink: `scroll_y` stayed at 41 while
        `max_scroll_y` grew 41 -> 53, so the newest twelve lines of the
        conversation left the screen the moment a slash was typed and came
        back only when the panel closed. Whether the reader was at the bottom
        is knowable only BEFORE the relayout, which is why app.py captures it
        there.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            transcript = app.query_one("#transcript")
            for index in range(60):
                transcript.write_system(f"line {index:02d}")
            await pilot.pause()
            assert transcript.scroll_offset.y >= transcript.max_scroll_y

            await pilot.press("slash")
            assert await settle(pilot, lambda: panel.display)
            await pilot.pause()

            assert transcript.scroll_offset.y >= transcript.max_scroll_y, (
                f"the transcript is parked {transcript.max_scroll_y - transcript.scroll_offset.y} "
                f"rows above its end, so the newest lines of the conversation "
                f"scrolled out of view when the panel opened")

# --- batch 56: the window slides instead of wrapping early ------------------


def _highlighted_rows(panel) -> list[str]:
    """The rows the panel drew under SUGGEST_HIGHLIGHT.

    Both rows of a two-line entry carry the style, so this is what can see
    WHICH entry is highlighted rather than merely that one is.
    """
    body = panel.render()
    rows = body.plain.split("\n")
    starts, position = [], 0
    for row in rows:
        starts.append(position)
        position += len(row) + 1
    found = []
    for span in body.spans:
        if span.style != SUGGEST_HIGHLIGHT:
            continue
        for index, start in enumerate(starts):
            if start < span.end and span.start < start + len(rows[index]):
                if rows[index] not in found:
                    found.append(rows[index])
    return found


def _border_rows(app, panel):
    """The panel's drawn top and bottom border rows.

    Off the COMPOSITOR rather than off `border_subtitle`, which is
    batch 57's lesson: the attribute can be right while the row is
    stale or clipped, and only one of those is what a reader sees.
    """
    strips = app.screen._compositor.render_strips()
    top = panel.region.y
    bottom = panel.region.y + panel.region.height - 1
    return strips[top].text, strips[bottom].text


class TestThePanelSaysWhichKeysItSpends:
    """Batch 62. Four keys change meaning while the panel is open, and
    none of them was written anywhere in the TUI.

    The hint rides the bottom border because the top one is taken: at 80
    columns the label budget is 52 cells, the count is 25 and the hint is
    42. The footer cannot carry it either -- `Screen.active_bindings`
    drops a binding only on `check_action` returning `is False`, and
    batch 55 needs `None` there so tab still reaches the focus system
    with the panel shut.
    """

    @pytest.mark.asyncio
    async def test_the_panel_says_which_keys_it_spends(self):
        """All three parts, on the DRAWN row, un-ellipsised.

        The no-ellipsis half is not decoration. `_budget` measures the
        label against `width - 2`, and that 2 is the difference between
        the width textual hands the widget and the width it truncates a
        border label at -- which is a function of `#slash-suggest`'s
        border and padding in app.tcss. Change either and the arithmetic
        is wrong; an ellipsis on the drawn row is how that surfaces.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            await pilot.press("slash")
            assert await settle(pilot, lambda: panel.display)

            _, bottom = _border_rows(app, panel)
            for part in (SUGGEST_HINT_MOVE,) + SUGGEST_HINT_REST:
                assert part in bottom, (
                    f"the drawn bottom border is {bottom!r}; it has to "
                    f"say {part!r}, because nothing else in the TUI "
                    f"does")
            assert "…" not in bottom, (
                f"the hint was truncated at 80 columns: {bottom!r}. "
                f"_budget measures against `width - 2`, and that 2 "
                f"comes from #slash-suggest's border and padding -- if "
                f"either moved, the budget is now wrong")

    @pytest.mark.asyncio
    async def test_a_single_match_does_not_offer_an_arrow_that_cannot_move(
            self):
        """With one match the arrows do nothing, so the hint drops them.

        The title's own rule (batch 56: a range on a list with nowhere to
        go is noise) applied to a control instead of to a count. Both
        halves are asserted -- the string AND the fact it claims -- because
        a test of the string alone would still pass on the day `move()`
        started wrapping somewhere.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            await pilot.press("slash", "r", "e", "s", "e", "a")
            assert await settle(pilot, lambda: len(panel._matches) == 1)

            _, bottom = _border_rows(app, panel)
            assert SUGGEST_HINT_MOVE not in bottom, (
                f"the drawn bottom border is {bottom!r}; with one match "
                f"the arrows move nothing, so offering them is a claim "
                f"about a key that does not act")
            for part in SUGGEST_HINT_REST:
                assert part in bottom, (
                    f"{part!r} still works with one match and is gone "
                    f"from {bottom!r}")

            before = panel.chosen
            panel.move(1)
            assert panel.chosen is before, (
                "move() changed the selection with one match, so the "
                "hint is now wrong to omit the arrows")

    @pytest.mark.parametrize(
        "width", [80, 54, 44, 43, 38, 34, 33, 20, 13, 12])
    def test_the_hint_never_overflows_the_border(self, width):
        """Swept with no pilot, for batch 55's reason.

        A border label is truncated at `width - 2` cells here, so a hint
        one cell over renders as `esc dism…` -- furniture rather than
        help. Parts drop from the left until what is left fits, possibly
        to nothing, and every value must therefore be a whole number of
        parts joined by the separator.

        `cell_len`, not `len`: the arrows are East-Asian ambiguous width,
        like the separator this panel already ships.
        """
        panel = SlashSuggest()
        panel._matches = list(commands.all())
        panel._budget(width)
        hint = panel.border_subtitle or ""

        assert cell_len(hint) <= width - 2, (
            f"the hint is {cell_len(hint)} cells at width {width}, and "
            f"textual truncates a border label at {width - 2}: {hint!r}")
        assert "…" not in hint, (
            f"{hint!r} was cut mid-part; parts drop whole or not at all")
        if hint:
            parts = hint.split(SUGGEST_HINT_SEP)
            allowed = (SUGGEST_HINT_MOVE,) + SUGGEST_HINT_REST
            assert all(part in allowed for part in parts), (
                f"{hint!r} split into {parts!r}, which is not a run of "
                f"whole hint parts")

    @pytest.mark.asyncio
    async def test_the_hint_and_the_count_are_the_same_weight(self):
        """Both labels on one box render in the same colour.

        Measured before it was written: a border subtitle with no rule
        renders in $primary -- the border's own green -- while the title
        renders in $text-muted. Nothing else fails if
        `border-subtitle-color` is dropped from app.tcss; the hint simply
        becomes the loudest thing on a box whose own count is quiet.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            await pilot.press("slash")
            assert await settle(pilot, lambda: panel.display)

            compositor = app.screen._compositor
            top = panel.region.y
            bottom = panel.region.y + panel.region.height - 1
            title = compositor.get_style_at(panel.region.x + 3, top)
            subtitle = compositor.get_style_at(
                panel.region.x + panel.region.width - 6, bottom)
            assert subtitle.color == title.color, (
                f"the count draws in {title.color!r} and the hint in "
                f"{subtitle.color!r}; an unstyled subtitle takes the "
                f"border colour, so app.tcss has to say otherwise")

    def test_measuring_twice_does_not_ask_for_a_third_paint(self):
        """The change-guards, and they are not tidiness.

        `_BorderTitle.__set__` calls `refresh()`, and `_budget` runs from
        `render()` -- so an unguarded assignment schedules a paint from
        inside a paint, on every paint. It converges only because the
        second measurement compares equal, which is what this asserts.
        Covers the title as well, which has carried the guard since batch
        56 and never had a pin for it.
        """
        panel = SlashSuggest()
        panel._matches = list(commands.all())
        panel._budget(54)

        painted = []
        panel.refresh = lambda *a, **k: painted.append(1)
        panel._budget(54)
        assert not painted, (
            f"a second measurement at the same width asked for "
            f"{len(painted)} more paint(s); the border labels are "
            f"assigned unguarded, so every render schedules another")


class TestTheWindowSlidesOverTheMatches:
    """Batch 56. Arrowing past the last DRAWN entry scrolls the list.

    Batch 55 wrapped there instead, so a bare slash offered twenty-six
    commands, drew four, and made the other twenty-two unreachable by
    keyboard under a title that said twenty-six.

    The window is derived rather than stored: `move()` picks a command out
    of all the matches and `_budget()` scrolls the least it can to keep it
    on screen. Everything below is measured against that, at 80 columns,
    where the entries are one or two rows each.
    """

    @pytest.mark.asyncio
    async def test_going_past_the_last_visible_entry_scrolls(self):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            await pilot.press("slash")
            assert await settle(pilot, lambda: panel.display)
            assert [c.name for c in panel.visible] == [
                "agent", "claims", "classifier", "compact"]

            for _ in range(4):
                await pilot.press("down")
            assert await settle(pilot, lambda: panel.chosen.name == "config")

            assert [c.name for c in panel.visible] == [
                "claims", "classifier", "compact", "config"], (
                f"the window is {[c.name for c in panel.visible]}; a fourth "
                f"down should have dropped /agent off the top and brought "
                f"/config in at the bottom, not cycled back to the start")

    @pytest.mark.asyncio
    async def test_the_window_can_drop_one_and_gain_two(self):
        """The case that falls out of the ROW budget rather than a rule.

        `/embedder` and `/forget` are two rows between them, so the step
        that needs `/embedder` on screen drops one entry and gains TWO, and
        the panel goes from four entries to five without either cap moving.
        Eleven downs since batch 348's `/doctor` sorted in before `/effort`
        (ten since batch 248's `/classifier`, nine since batch 184's
        `/disconnect`).
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            await pilot.press("slash")
            assert await settle(pilot, lambda: panel.display)

            for _ in range(11):
                await pilot.press("down")
            assert await settle(pilot, lambda: panel.chosen.name == "embedder")

            assert [c.name for c in panel.visible] == [
                "critic", "disconnect", "doctor", "effort", "embedder"], (
                f"the window is {[c.name for c in panel.visible]}")
            assert panel.shown == 5
            assert panel.size.height <= 8, (
                f"the window grew to {panel.size.height} rows; gaining two "
                f"entries must still respect the budget")

    @pytest.mark.asyncio
    async def test_scrolling_back_up_walks_the_window_home(self):
        """The up direction is its own path -- `min(_first, _selected)` --
        and a window that only ever advanced would strand the reader at
        the bottom of a list they had scrolled into."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            await pilot.press("slash")
            assert await settle(pilot, lambda: panel.display)

            for _ in range(11):
                await pilot.press("down")
            assert await settle(pilot, lambda: panel.chosen.name == "embedder")
            scrolled = [c.name for c in panel.visible]

            # One up, still inside the window: the SELECTION moves and the
            # window does not. A budget that recomputed from the top rather
            # than from where the window already is would scroll here for
            # no reason, and the list would jitter under the reader.
            await pilot.press("up")
            assert await settle(pilot, lambda: panel.chosen.name == "effort")
            assert [c.name for c in panel.visible] == scrolled, (
                f"the window moved to {[c.name for c in panel.visible]} for "
                f"a selection it was already showing")

            for _ in range(10):
                await pilot.press("up")
            assert await settle(pilot, lambda: panel.chosen.name == "agent")

            assert [c.name for c in panel.visible] == [
                "agent", "claims", "classifier", "compact"], (
                f"the window came home to {[c.name for c in panel.visible]}")

    @pytest.mark.asyncio
    async def test_the_wrap_is_over_every_match_not_the_visible_ones(self):
        """Wrapping is kept; the boundary moves to the real end of the list."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            await pilot.press("slash")
            assert await settle(pilot, lambda: panel.display)

            await pilot.press("up")
            assert await settle(pilot, lambda: panel.chosen.name == "window"), (
                "up from the first entry wrapped to the last DRAWN command "
                "rather than to the last one that matched")
            assert [c.name for c in panel.visible][-1] == "window"

            await pilot.press("down")
            assert await settle(pilot, lambda: panel.chosen.name == "agent")
            assert [c.name for c in panel.visible][0] == "agent", (
                "wrapping forward left the window at the tail")

    @pytest.mark.asyncio
    async def test_the_drawn_highlight_follows_the_scrolled_window(self):
        """The row that is REVERSED, not the index that was stored.

        `render()` walks the window, so the highlight is at
        `_selected - _first`; forget the subtraction and the wrong entry
        lights up the moment the list scrolls, while `chosen` keeps
        returning the right one and every other assertion here passes.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            await pilot.press("slash")
            assert await settle(pilot, lambda: panel.display)
            for _ in range(11):
                await pilot.press("down")
            assert await settle(pilot, lambda: panel.chosen.name == "embedder")

            rows = _highlighted_rows(panel)
            assert rows, "nothing was drawn highlighted"
            assert "/embedder" in rows[0], (
                f"the highlighted rows are {[r.strip() for r in rows]}, but "
                f"the chosen command is /embedder")

    @pytest.mark.asyncio
    async def test_the_title_says_where_the_window_is(self):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            await pilot.press("slash")
            assert await settle(pilot, lambda: panel.display)
            assert panel.border_title.startswith(
                f"1-4 of {len(commands.all())} ")

            for _ in range(4):
                await pilot.press("down")
            assert await settle(pilot, lambda: panel.chosen.name == "config")
            assert panel.border_title.startswith(
                f"2-5 of {len(commands.all())} "), (
                f"the title reads {panel.border_title!r}; once the window "
                f"has moved, a count alone cannot say where it is")

    @pytest.mark.asyncio
    async def test_a_list_that_fits_keeps_its_plain_count(self):
        """No range where there is nowhere to be. `1-1 of 1` is noise."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")

            # /t, not /c: batch 84 made the c list five long and batch 163
            # six, and this case needs a prefix whose matches all fit.
            await pilot.press("slash", "t")
            assert await settle(pilot, lambda: panel.shown == 4)
            assert panel.border_title.startswith("4 of 4 "), (
                f"the title reads {panel.border_title!r}; all four matches "
                f"are on screen, so there is no window to place")

    @pytest.mark.asyncio
    async def test_the_transcript_stays_pinned_while_the_window_scrolls(self):
        """The re-pin's second and harder case.

        Opening the panel takes rows once. SCROLLING it takes and gives
        back a row on most keypresses -- measured, the window is four
        entries over seven rows at the top of the list, four over eight one
        step later, five over seven in the middle -- and each of those
        resizes unpins the transcript unless the move goes through app.py's
        capture. Nothing about the panel can see that; only the handler
        that holds both widgets can.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            transcript = app.query_one("#transcript")
            for index in range(60):
                transcript.write_system(f"line {index:02d}")
            await pilot.pause()

            await pilot.press("slash")
            assert await settle(pilot, lambda: panel.display)
            heights = {panel.size.height}
            for _ in range(8):
                await pilot.press("down")
                await pump(pilot, 4)
                heights.add(panel.size.height)
                drawn = len(panel.render().plain.split("\n"))
                assert drawn == panel.size.height, (
                    f"the panel drew {drawn} rows while "
                    f"measured at {panel.size.height}; a window that changes "
                    f"SIZE has to refresh with layout=True or the extra row "
                    f"is clipped where nobody can see it")
                assert (transcript.scroll_offset.y
                        >= transcript.max_scroll_y), (
                    f"scrolling the suggestions parked the transcript "
                    f"{transcript.max_scroll_y - transcript.scroll_offset.y} "
                    f"rows above its end")
            assert len(heights) > 1, (
                f"the panel never changed height ({heights}), so this test "
                f"never exercised the resize it exists for")

    @pytest.mark.parametrize("width", [40, 54, 70, 100])
    def test_the_window_stays_inside_its_budget_at_every_position(self, width):
        """Every selection, four widths, no pilot.

        Batch 55's lesson applied up front rather than after a mutation
        survived: a pilot walks the positions its keystrokes reach, and
        the invariant is about all of them. This walks the selection the
        way a held-down arrow key would, carrying `_first` between steps,
        so it also pins that the scroll is MINIMAL -- a window that jumped
        further than it had to would still satisfy every clause below
        except the last.
        """
        panel = SlashSuggest()
        panel._matches = commands.all()
        seen_starts = []
        for selected in range(len(panel._matches)):
            panel._selected = selected
            panel._budget(width)
            rows = panel.render().plain.split("\n")

            assert len(rows) <= SUGGEST_MAX_ROWS, (
                f"selection {selected} at width {width} drew {len(rows)} "
                f"rows past a budget of {SUGGEST_MAX_ROWS}")
            assert panel.shown <= SUGGEST_MAX_ENTRIES, (
                f"selection {selected} at width {width} showed "
                f"{panel.shown} entries")
            assert panel._first <= selected < panel._first + panel.shown, (
                f"selection {selected} at width {width} sits outside the "
                f"window [{panel._first}, {panel._first + panel.shown}); the "
                f"highlight would be invisible and enter would complete a "
                f"command nobody can see")
            for row in rows:
                assert cell_len(row) == width
            seen_starts.append(panel._first)

        assert seen_starts == sorted(seen_starts), (
            f"the window start went backwards while the selection only went "
            f"forwards: {seen_starts}")
        assert seen_starts[0] == 0, "the window did not start at the top"


# --- batch 57: ctrl+c means one thing everywhere ----------------------------
#
# It used to mean four, depending on focus: copy in the prompt (and
# NOTHING there without a selection), quit outright one tab away, nothing
# at all under a modal, copy again in a modal's Input. README promised it
# quit. It now takes two presses everywhere, and a press over a selection
# is a copy in either state -- so selecting a typed prompt to copy it
# cannot end the session by accident.


def _quit_key_row(app) -> str:
    """The ctrl+c entry AS THE FOOTER DREW IT.

    On the drawn row rather than on the binding, and that is the whole
    reason this helper exists: `check_action` returning None instead of
    False leaves the DISPATCH correct -- textual walks past a refused
    action to the next binding for the same key -- while
    `Screen.active_bindings`, which is keyed by key, keeps the first
    binding and its stale label forever. A test that read the binding
    object would pass against the one bug this can see.
    """
    from textual.widgets._footer import FooterKey

    for key in app.query(FooterKey):
        if key.key == "ctrl+c":
            rows = key.render_lines(key.region.reset_offset)
            return "".join(seg.text for seg in rows[0]).strip() if rows else ""
    return ""


#: The quit binding's footer entry. Always live -- nothing disables it --
#: so it is the reference `_footer_dim` measures against.
LIVE_FOOTER_KEY = "^c"


def _footer_dim(app, key: str) -> bool:
    """Whether the footer drew `key`'s entry greyed, off the SCREEN.

    `_quit_key_row`'s reason one door along: `check_action` returning
    None leaves the binding in `active_bindings` marked disabled, and
    whether the footer then paints it dim is a fact about the drawn
    cell. Reading `enabled` off the binding would pass even when
    nothing raised the signal that makes the footer repaint.

    A COMPARISON against a live entry rather than a read of one
    attribute, and the textual pin move is why. `dim` is resolved into
    the drawn colour now instead of reaching the cell as an attribute.
    Measured on dark-plain, the same disabled `^\u2191`:

        textual 1.0.0   dim=True    #b8c1d1
        textual 8.2.8   dim=False   #838a98

    against a live `^c` that is dim=None / #b8c1d1 on both. So the
    greying never stopped happening and only its expression moved --
    which is a thing `.dim` alone cannot say, and "drawn differently
    from a live entry" says on either version.
    """
    compositor = app.screen._compositor
    strips = compositor.render_strips()
    row = len(strips) - 1
    text_row = strips[row].text

    def drawn(entry: str):
        style = compositor.get_style_at(text_row.index(entry), row)
        return (style.dim, style.color)

    return drawn(key) != drawn(LIVE_FOOTER_KEY)


class TestRecallingAPromptAlreadySent:
    """Batch 63. ctrl+up walks back through what was submitted.

    The pair was chosen by elimination. ctrl+p is textual's
    COMMAND_PALETTE_BINDING, bound priority=True, and the palette is
    enabled here on purpose -- `watch_theme` exists because it sets
    App.theme directly. The plain arrows already mean two things: the
    cursor in a box batch 54 made multi-line, and the suggestion
    panel's highlight since batch 55.

    The state machine is `tests/test_history.py`'s. What is asserted
    here is that the keys reach it, that the box and cursor end up
    right, and that the footer says so.
    """

    @pytest.mark.asyncio
    async def test_ctrl_up_brings_back_the_last_prompt(self):
        """And the cursor lands at the END of it.

        `load_text` leaves the cursor at the start of the document, so
        without `move_cursor` the next character typed would land in
        FRONT of the recalled prompt -- `_complete()` fixes the same
        thing for the same reason.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            prompt = app.query_one("#prompt", PromptInput)
            prompt.focus()
            for sent in ("first message", "second message"):
                prompt.value = sent
                await pilot.press("enter")
                assert await settle(pilot, lambda: not prompt.value)

            await pilot.press("ctrl+up")
            assert await settle(
                pilot, lambda: prompt.value == "second message"), (
                f"the box holds {prompt.value!r}; ctrl+up has to bring "
                f"back the prompt that was just sent")
            assert prompt.cursor_location == (0, len("second message")), (
                f"the cursor is at {prompt.cursor_location}; it has to "
                f"be at the END or the next keystroke lands in front "
                f"of the recalled text")

            await pilot.press("ctrl+up")
            assert await settle(
                pilot, lambda: prompt.value == "first message")
            await pilot.press("ctrl+up")
            await pump(pilot, 4)
            assert prompt.value == "first message", (
                f"the box holds {prompt.value!r}; a press at the oldest "
                f"entry has to be inert rather than wrapping round")

    @pytest.mark.asyncio
    async def test_an_edit_is_handed_back_rather_than_walked_past(self):
        """The rule the whole design turns on, through the real keys.

        Recall, type over it, recall again: the edit is not lost. It
        becomes the draft, so ctrl+down gives it back. The pure tests
        pin the arithmetic; this pins that the box's CURRENT text is
        what reaches it, which is the one thing they cannot see.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            prompt = app.query_one("#prompt", PromptInput)
            prompt.focus()
            prompt.value = "the original"
            await pilot.press("enter")
            assert await settle(pilot, lambda: not prompt.value)

            await pilot.press("ctrl+up")
            assert await settle(
                pilot, lambda: prompt.value == "the original")
            await pilot.press("!")
            assert await settle(
                pilot, lambda: prompt.value == "the original!")

            await pilot.press("ctrl+up")
            assert await settle(
                pilot, lambda: prompt.value == "the original")
            await pilot.press("ctrl+down")
            assert await settle(
                pilot, lambda: prompt.value == "the original!"), (
                f"the box holds {prompt.value!r}; the edit had to be "
                f"kept as the draft, or recalling twice destroys "
                f"typing -- which is the loss this feature exists to "
                f"prevent")

    @pytest.mark.asyncio
    async def test_a_multiline_draft_still_moves_its_own_cursor(self):
        """The reason the plain arrows were not taken.

        Batch 54 made this box multi-line and batch 55 gave the arrows
        to the suggestion panel. A third meaning would have had to be
        gated on the cursor's line, and this is what that avoids: with
        a two-line draft, up and down move the cursor and ctrl+j still
        breaks a line.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            prompt = app.query_one("#prompt", PromptInput)
            prompt.focus()
            prompt.value = "sent earlier"
            await pilot.press("enter")
            assert await settle(pilot, lambda: not prompt.value)

            await pilot.press("h", "i", "ctrl+j", "t", "h", "e", "r", "e")
            assert await settle(pilot, lambda: prompt.value == "hi\nthere")
            assert prompt.cursor_location == (1, 5)

            await pilot.press("up")
            assert await settle(
                pilot, lambda: prompt.cursor_location[0] == 0), (
                f"up moved to {prompt.cursor_location}; with history "
                f"recall on ctrl+up the plain arrow has to stay the "
                f"cursor's")
            assert prompt.value == "hi\nthere", (
                f"the box holds {prompt.value!r}; a plain arrow must "
                f"not recall over a draft")

    @pytest.mark.asyncio
    async def test_a_recalled_command_does_not_open_the_panel(self):
        """Assignment is the API, typing is the user (batch 55).

        Recall goes through `.value`, so `load_text` marks it an API
        edit and the suggestion panel closes rather than opening a
        completion list over a command the reader has already chosen.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            prompt = app.query_one("#prompt", PromptInput)
            panel = app.query_one("#slash-suggest")
            prompt.focus()
            prompt.value = "/help"
            await pilot.press("enter")
            assert await settle(pilot, lambda: not prompt.value)

            await pilot.press("ctrl+up")
            assert await settle(pilot, lambda: prompt.value == "/help")
            await pump(pilot, 4)
            assert not panel.display, (
                "the suggestion panel opened over a recalled command; "
                "assignment is not typing, and batch 55's load_text "
                "seam is what says so")

    @pytest.mark.asyncio
    async def test_a_refused_message_is_not_remembered(self):
        """A prompt that was never sent is not something to recall.

        A non-slash message submitted while `_busy` is refused BEFORE
        the box is cleared, so the text is still on screen -- and
        recording it would put a duplicate one press away from a box
        that already holds it.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            prompt = app.query_one("#prompt", PromptInput)
            prompt.focus()
            app._busy = True
            prompt.value = "this will be refused"
            await pilot.press("enter")
            await pump(pilot, 4)

            assert prompt.value == "this will be refused", (
                "the refusal cleared the box, which is the loss the "
                "busy check exists to prevent")
            assert len(app._history) == 0, (
                "a refused message was remembered; `remember` has to "
                "sit after the busy check, not before it")

    @pytest.mark.asyncio
    async def test_the_footer_entries_are_grey_until_there_is_history(self):
        """And they stop being grey the moment there is.

        `check_action` returns None rather than False here, which is
        batch 57's distinction used the other way round: None KEEPS the
        binding in `active_bindings` marked disabled, so the footer
        greys the entry instead of dropping it and reflowing, while the
        press is still declined.

        Asserted on the drawn cell. The `Footer` recomposes off the
        screen's bindings signal and nothing in a submit raises it, so
        a version that never calls `refresh_bindings()` has correct
        bindings and a permanently grey row -- and only the screen can
        tell them apart.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await pump(pilot, 4)
            for key in ("^\u2191", "^\u2193"):
                assert _footer_dim(app, key) is True, (
                    f"the footer drew {key} live with nothing to "
                    f"recall; check_action has to refuse it while the "
                    f"history is empty")

            prompt = app.query_one("#prompt", PromptInput)
            prompt.focus()
            prompt.value = "something to recall"
            await pilot.press("enter")
            assert await settle(pilot, lambda: not prompt.value)
            assert await settle(
                pilot, lambda: _footer_dim(app, "^\u2191") is not True), (
                "the footer entry stayed grey after the first prompt; "
                "the Footer recomposes off the screen's bindings "
                "signal and nothing but refresh_bindings() raises it")
            assert _footer_dim(app, "^\u2193") is not True


class TestTheQuitGesture:
    """Batch 57. Two presses to quit, and a copy is never one of them."""

    @pytest.mark.asyncio
    async def test_ctrl_c_reaches_the_app_while_the_prompt_has_focus(self, mocker):
        """The defect itself. `("ctrl+c", "quit")` was an ordinary app
        binding and `TextArea` binds ctrl+c to `copy`, so with the prompt
        focused -- which is where focus sits almost always -- the key did
        nothing at all when there was no selection to copy."""
        # Pinned: the arm expires on a 2.0s WALL-CLOCK timer, and
        # `pilot.pause()` costs 21ms idle against 1021ms with one busy
        # sibling thread, so a loaded run can close the window before
        # the assertion that looks for it reaches it (batch 157).
        mocker.patch("tui.app.QUIT_CONFIRM_S", 30)

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app.focused is app.query_one("#prompt"), \
                "focus did not start in the prompt; this proves nothing"

            await pilot.press("ctrl+c")
            await pilot.pause()

            assert app._quit_armed, (
                "ctrl+c did not reach the app with the prompt focused — the "
                "prompt's own copy binding shadowed it, which is the defect")
            assert not app._shutting_down, "the first press quit outright"

    @pytest.mark.asyncio
    async def test_a_second_press_inside_the_window_quits(self, mocker):
        # Pinned: the arm expires on a 2.0s WALL-CLOCK timer, and
        # `pilot.pause()` costs 21ms idle against 1021ms with one busy
        # sibling thread, so a loaded run can close the window before
        # the assertion that looks for it reaches it (batch 157).
        mocker.patch("tui.app.QUIT_CONFIRM_S", 30)

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("ctrl+c")
            await pilot.pause()
            await pilot.press("ctrl+c")
            await pilot.pause()

            assert app._shutting_down, "two presses did not quit"

    @pytest.mark.asyncio
    async def test_a_press_after_the_window_arms_again_instead(self, mocker):
        """The window is what makes it a gesture rather than a latch: a
        ctrl+c now and another one minutes later is two accidents, not a
        decision."""
        mocker.patch("tui.app.QUIT_CONFIRM_S", 0.05)

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("ctrl+c")
            assert await settle(pilot, lambda: not app._quit_armed), \
                "the window never closed"

            # Widened before the late press, or the arm it is supposed to
            # leave behind expires inside the assertion that looks for it.
            mocker.patch("tui.app.QUIT_CONFIRM_S", 30)
            await pilot.press("ctrl+c")
            await pilot.pause()

            assert not app._shutting_down, (
                "a press after the window closed quit outright rather than "
                "arming again")
            assert app._quit_armed, "the late press armed nothing"

    @pytest.mark.asyncio
    async def test_a_press_over_a_selection_copies_and_does_not_arm(self):
        """The case the two presses exist for. `priority=True` is what
        makes ctrl+c reach the app at all, and it pre-empts the prompt's
        own copy completely -- measured, the clipboard stayed empty. So
        the app does the copy, and doing it is the whole answer: nothing
        is armed and nothing is asked."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            prompt = app.query_one("#prompt")
            prompt.value = "a question worth keeping"
            prompt.focus()
            await pilot.pause()
            prompt.select_all()
            await pilot.pause()

            await pilot.press("ctrl+c")
            await pilot.pause()

            assert app._clipboard == "a question worth keeping", (
                "ctrl+c over a selection did not copy — the priority binding "
                "took the key and gave nothing back")
            assert not app._quit_armed, "copying armed the quit"
            assert not app._shutting_down

    @pytest.mark.asyncio
    async def test_a_press_over_a_selection_while_armed_still_only_copies(
            self, mocker):
        """The other half of the same rule, and the one that makes it a
        rule rather than a first-press special case: no sequence of copies
        can end the session, however the gesture is standing."""
        from textual.widgets.text_area import Selection

        # Pinned: the arm expires on a 2.0s WALL-CLOCK timer, and
        # `pilot.pause()` costs 21ms idle against 1021ms with one busy
        # sibling thread, so a loaded run can close the window before
        # the assertion that looks for it reaches it (batch 157).
        mocker.patch("tui.app.QUIT_CONFIRM_S", 30)

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            prompt = app.query_one("#prompt")
            prompt.value = "keep me"
            prompt.focus()
            await pilot.pause()
            prompt.selection = Selection.cursor(prompt.document.end)
            await pilot.pause()

            await pilot.press("ctrl+c")
            await pilot.pause()
            assert app._quit_armed, "the first press did not arm"

            prompt.select_all()
            await pilot.pause()
            await pilot.press("ctrl+c")
            await pilot.pause()

            assert not app._shutting_down, (
                "a copy was accepted as the second half of the quit gesture")
            assert app._clipboard == "keep me", "the copy did not happen"

    @pytest.mark.asyncio
    async def test_the_footer_says_what_a_second_press_will_do(self, mocker):
        """The armed state has exactly one visible consequence, so it is
        asserted where a person would read it."""
        # Pinned: the arm expires on a 2.0s WALL-CLOCK timer, and
        # `pilot.pause()` costs 21ms idle against 1021ms with one busy
        # sibling thread, so a loaded run can close the window before
        # the assertion that looks for it reaches it (batch 157).
        mocker.patch("tui.app.QUIT_CONFIRM_S", 30)

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.pause()
            assert _quit_key_row(app) == "^c Quit", (
                f"the footer reads {_quit_key_row(app)!r} at rest")

            await pilot.press("ctrl+c")
            await pilot.pause()
            await pilot.pause()

            assert _quit_key_row(app) == "^c Press again to quit", (
                f"the footer reads {_quit_key_row(app)!r} while armed; if it "
                f"still says 'Quit', check_action is returning None where it "
                f"must return False")

    @pytest.mark.asyncio
    async def test_the_footer_goes_back_when_the_window_closes(self, mocker):
        """A label that armed and never disarmed would be a lie for the
        rest of the session."""
        mocker.patch("tui.app.QUIT_CONFIRM_S", 0.05)

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("ctrl+c")
            assert await settle(
                pilot, lambda: _quit_key_row(app) == "^c Quit"), (
                f"the footer stayed at {_quit_key_row(app)!r} after the "
                f"window closed")

    @pytest.mark.asyncio
    async def test_ctrl_c_arms_and_quits_from_under_a_modal(self, mocker):
        """`ModalScreen` blocks non-priority app bindings, so ctrl+c did
        nothing at all here — the one place a person most wants a way
        out. `priority=True` is what reaches past it."""
        mocker.patch("tui.app.storage.list_threads",
                     return_value=_one_thread(uuid4()))

        # Pinned: the arm expires on a 2.0s WALL-CLOCK timer, and
        # `pilot.pause()` costs 21ms idle against 1021ms with one busy
        # sibling thread, so a loaded run can close the window before
        # the assertion that looks for it reaches it (batch 157).
        mocker.patch("tui.app.QUIT_CONFIRM_S", 30)

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.press("ctrl+t")
            assert await settle(
                pilot, lambda: isinstance(app.screen, ThreadPickerScreen))

            await pilot.press("ctrl+c")
            await pilot.pause()
            assert app._quit_armed, "ctrl+c did not reach the app under a modal"

            await pilot.press("ctrl+c")
            await pilot.pause()
            assert app._shutting_down, "two presses under a modal did not quit"

    @pytest.mark.asyncio
    async def test_quitting_by_gesture_releases_a_blocked_worker(
            self, _mocked_loop, monkeypatch):
        """ARCHITECTURE §4.14: every dismissal must put a boolean on the
        channel. Quitting was already a dismissal path; batch 57 adds a
        second KEY that reaches it, and it has to funnel through `exit()`
        like the first."""
        # Pinned like the rest of the class (batch 157): the two presses
        # straddle a `pilot.pause()`, and on a loaded runner that pause
        # outlasted the 2.0s arm, so the second press armed again.
        _mocked_loop.patch("tui.app.QUIT_CONFIRM_S", 30)
        _mocked_loop.patch("core.loop.registry.approval_needed",
                           return_value=True)
        _mocked_loop.patch("core.loop.registry.dispatch")
        monkeypatch.setattr("tui.app.queue.Queue", _RecordingQueue)

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "do a thing"
            await pilot.press("enter")
            assert await settle(
                pilot, lambda: isinstance(app.screen, PermissionScreen))

            channel = app._permission_channel
            assert channel is not None and channel.puts == []

            await pilot.press("ctrl+c")
            await pilot.pause()
            await pilot.press("ctrl+c")

            # A PREDICATE AND NOT A PAUSE, and this is the one site in
            # TECHNICAL_DEBT 85's table of six where that matters (batch
            # 151). A key is POSTED to the message pump, so the binding
            # has not necessarily fired when `press` returns; what used to
            # be here was `await pilot.pause()`, which ends on
            # `wait_for_idle(0)` -- a process-wide CPU heuristic, 21ms with
            # nothing burning CPU in-process and 1021ms with one busy
            # sibling thread. That is not a guarantee that the handler ran,
            # and in batch 138's 635-second run it was not one: this test
            # failed with `channel.puts == []` and passed alone, in its own
            # class, and three times under a narrowed parallel selection.
            #
            # The other five in that table assert state produced by one of
            # the test's OWN statements -- measured, with `Pilot.pause`
            # replaced by a bare `asyncio.sleep(0)`, all six still pass --
            # so they keep their pauses and the entry carries the
            # correction.
            assert await settle(pilot, lambda: channel.puts == [False]), (
                "quitting by ctrl+c left the worker blocked on the "
                "permission channel")

    @pytest.mark.asyncio
    async def test_the_command_still_quits_on_one_invocation(self):
        """Typing a command is already deliberate; only the key needed
        confirming."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "/quit"
            await pilot.press("enter")
            await pilot.pause()

            assert app._shutting_down, "/quit stopped quitting"


class TestTheCommandAliases:
    """Batch 57. `/exit` and `/bye` are `/quit`, and the LISTS stay
    canonical: one row per command in `/help`, and a bare slash still
    offers the menu it always did."""

    def test_an_alias_dispatches_to_the_command_it_names(self):
        assert commands.get("exit") is commands.get("quit")
        assert commands.get("bye") is commands.get("quit")

    def test_an_alias_is_matched_case_insensitively(self):
        """`dispatch` lowercases, so `/BYE` runs; `matching` had better
        offer it while it is being typed."""
        assert [c.name for c in commands.matching("/BY")] == ["bye"]

    def test_the_aliases_are_not_commands(self):
        """The lists are the canonical ones, and a bare slash is the
        MENU: it is what someone who does not know the commands presses,
        and a menu names each thing once."""
        names = commands.names()
        assert "quit" in names
        assert not ({"exit", "bye"} & set(names))
        assert not ({"exit", "bye"} & {c.name for c in commands.all()})
        assert commands.matching("/") == commands.all(), (
            "a bare slash stopped listing exactly the registered commands")

    @pytest.mark.asyncio
    async def test_typing_toward_an_alias_offers_it_and_completes_it(self):
        """A guess is not browsing: the answer to `/ex` is whether it
        works. The row carries the ALIAS as its name, so completion fills
        in what was being typed rather than correcting it to `/quit`."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            prompt = app.query_one("#prompt")

            await pilot.press("slash", "e", "x")
            assert await settle(pilot, lambda: panel.display)
            assert [c.name for c in panel.visible] == ["exit"]

            await pilot.press("enter")
            await pilot.pause()

            assert prompt.value == "/exit ", (
                f"enter completed {prompt.value!r}; an alias row must "
                f"complete the name it drew")
            assert not panel.display, "the panel stayed open after completing"

    def test_the_alias_row_says_what_it_is_an_alias_of(self):
        """Offered without that, `/bye` reads as a command of its own,
        and `/help` -- which does not list it -- looks incomplete."""
        row, = commands.matching("/bye")
        assert "alias of /quit" in row.summary, (
            f"the offered row reads {row.summary!r}")

    @pytest.mark.asyncio
    async def test_help_names_the_aliases_on_the_commands_own_row(self):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "/help"
            await pilot.press("enter")
            await pilot.pause()

            rows = [line for line in
                    app.query_one("#transcript").as_text().splitlines()
                    if "/quit" in line]
            assert rows, "/help printed no row for /quit"
            assert "/exit" in rows[0] and "/bye" in rows[0], (
                f"the quit row is {rows[0].strip()!r}; an alias that is "
                f"named nowhere is one nobody finds")

    def test_an_alias_that_would_shadow_something_is_refused(
            self, monkeypatch):
        """Both directions, because both resolve SILENTLY otherwise:
        `get` prefers real names, so the alias would simply stop working
        and nothing would say why.

        The two are declared in the catalog first, past its own refusal of
        the same collisions (ROADMAP_v3 §89), so this is still the
        registry's check being tested."""
        from core.commands import CATALOG, CommandSpec
        from tui.commands import SlashCommand

        monkeypatch.setitem(CATALOG, "zzz-shadowing-alias", CommandSpec(
            "zzz-shadowing-alias", "x", aliases=("help",)))
        monkeypatch.setitem(CATALOG, "exit", CommandSpec("exit", "x"))
        with pytest.raises(ValueError, match="already a command"):
            commands.register(SlashCommand(
                "zzz-shadowing-alias", "x", lambda app, args: None,
                aliases=("help",)))
        with pytest.raises(ValueError, match="already an alias"):
            commands.register(SlashCommand(
                "exit", "x", lambda app, args: None))

        assert "zzz-shadowing-alias" not in commands.names(), \
            "the refused registration was written anyway"
        assert commands.get("exit") is commands.get("quit"), \
            "the refused registration displaced the alias"


# ---- batch 59: the sidebar scrolls -----------------------------------------
#
# EP3's trap, one layer out. `Static` + `max-height` + `overflow-y: auto`
# clips rather than scrolls, and #sidebar was a plain Vertical
# (`overflow: hidden hidden`) on top of that -- so with a todo list and a
# research run both up, the live research view was drawn entirely off screen
# with nothing saying so.


def _fill_sidebar(app):
    """A sidebar with everything in it: ravens, usage, a full checklist and
    a research run. This is the shape the clipping needed -- one panel alone
    fits on a 24-row terminal, which is why nothing caught it."""
    from tui.widgets import ResearchProgress, TodoPanel

    research = app.query_one("#research-progress", ResearchProgress)
    research.start_run()
    for i in range(8):
        research.pass_started(f"Pass {i}")
        research.pass_completed(f"Pass {i}", ok=True)
    for i in range(9):
        research.claim_extracted()
        research.claim_tiered(f"c{i}", "unverified_coverage")
    app.query_one("#todo-panel", TodoPanel).todos = [
        {"content": f"todo item {i}", "status": "pending"} for i in range(12)]
    app.query_one("#usage-line").display = True


class TestTheSidebarScrolls:
    """§16's sidebar, batch 59. Three separate failures, one cause."""

    @pytest.mark.asyncio
    async def test_a_full_sidebar_overflows_the_24_row_floor(self):
        """The premise. If this ever stops being true the two tests below
        are measuring nothing -- the same guard
        test_what_does_not_fit_the_payload_block_can_be_scrolled_to makes
        about its own fixture."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            _fill_sidebar(app)
            await pilot.pause()
            await pilot.pause()
            sidebar = app.query_one("#sidebar")
            wanted = sum(c.outer_size.height for c in sidebar.children
                         if c.display)
            have = sidebar.content_region.height

        assert wanted > have, (
            f"the sidebar's children want {wanted} rows and it has {have}; "
            "this fixture no longer overflows, so it cannot test overflow")

    @pytest.mark.asyncio
    async def test_what_does_not_fit_can_be_scrolled_to(self):
        """The property that matters, stated the way EP3 learned to state
        it: not "a scrollbar exists" but "every row is reachable".

        Measured before the fix: `allow_vertical_scroll` False and
        `max_scroll_y` 11 -- eleven rows the container had already computed
        and clipped anyway, with #research-progress entirely off screen."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            _fill_sidebar(app)
            await pilot.pause()
            await pilot.pause()
            sidebar = app.query_one("#sidebar")
            research = app.query_one("#research-progress")

            scrollable = sidebar.allow_vertical_scroll
            reachable = sidebar.max_scroll_y
            visible = sidebar.content_region.height
            content = sidebar.virtual_size.height

            sidebar.scroll_end(animate=False)
            await pilot.pause()
            await pilot.pause()
            landed = sidebar.scroll_offset.y
            # The bottom panel is in view once we have scrolled to the end.
            bottom = sidebar.content_region.y + sidebar.content_region.height
            research_top = research.region.y

        assert scrollable, (
            "#sidebar does not scroll; a Vertical is `overflow: hidden "
            "hidden`, so whatever does not fit is gone rather than below "
            "the fold")
        assert visible + reachable == content, (
            f"{content} rows of sidebar, {visible} shown, only {reachable} "
            "scrollable -- the remainder is truncated, not below the fold")
        assert landed == reachable, "scrolling to the end did not reach it"
        assert research_top < bottom, (
            "the research panel is still off screen at the bottom of the "
            "sidebar's own scroll")

    @pytest.mark.asyncio
    async def test_no_sidebar_panel_caps_itself_into_a_silent_clip(self):
        """EP3's rule, applied to the two panels that still broke it.

        A `Static` never reports content taller than its own box --
        `virtual_size` follows the clamped box, not the text -- so a
        `max-height` on one is a CLIP whose hidden rows no scrollbar
        anywhere can reach. Both panels carried one, and #research-progress
        was measured losing a row to it.

        Asserted through the STYLE rather than by drawing, because the
        symptom is invisible: the rows do not overflow, they cease to
        exist."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            _fill_sidebar(app)
            await pilot.pause()
            offenders = []
            for panel_id in ("#todo-panel", "#research-progress"):
                panel = app.query_one(panel_id)
                if panel.styles.max_height is not None:
                    offenders.append(
                        f"{panel_id} has max-height "
                        f"{panel.styles.max_height} and cannot scroll "
                        f"(allow_vertical_scroll="
                        f"{panel.allow_vertical_scroll})")

        assert not offenders, (
            "a Static bounded by max-height clips rather than scrolls "
            "(EP3): " + "; ".join(offenders))


# ---------------------------------------------------------------------------
# ---- Batch 61: the turn meter reaches the screen --------------------------
# ---------------------------------------------------------------------------
#
# tui/meters.py is tested directly in tests/test_meters.py -- arithmetic,
# no pilot, no clock. What is here is the WIRING, and the first test is the
# whole reason the batch exists: the figures have to keep moving while the
# commit cap is withholding a table, because that is the silence the user
# reported. A test driving ordinary prose passes with that defect fully
# intact.


class _Clock:
    """A monotonic clock the test drives. `tui/app.py` is the only file
    that reads a real one, which is what makes this a one-line patch."""

    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds
        return self.now


def _subtitle(app):
    return app.query_one("#prompt", PromptInput).border_subtitle


TABLE_DELTAS = ["| Domain | Skills |\n", "|---|---|\n",
                "| math | proof-writing |\n", "| code | refactoring |\n",
                "| prose | editing |\n"]


class TestTheTurnMeterReachesTheScreen:
    """Batch 61. The figures move while the table itself is still being
    withheld.
    """

    @pytest.mark.asyncio
    async def test_the_figures_move_while_a_table_is_being_withheld(self, mocker):
        """THE test for this batch.

        `commit_span` holds a table from its header row, and a table is exempt
        from HOLD_LIMIT -- so the gap has no upper bound and the screen can sit
        still for as long as the model keeps writing rows. Both halves are
        asserted together, because either alone passes with the bug in place:
        nothing new reaches the transcript, AND the border figures still change.
        """
        clock = _Clock()
        mocker.patch("tui.app.monotonic", clock)
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 24)) as pilot:
            app._busy = True
            await pilot.pause()

            drawn_before = len(app._transcript._entries)
            seen = []
            for delta in TABLE_DELTAS:
                clock.advance(1.0)
                app.post_message(LoopEventMessage(LoopEvent(token_delta=delta)))
                await pilot.pause()
                seen.append(_subtitle(app))

            assert len(app._transcript._entries) == drawn_before, \
                "a table row reached the transcript -- this test is not " \
                "exercising the hold it was written for"
            assert len(set(seen)) > 1, \
                "the figures froze while the table was being withheld, which " \
                "is the exact silence this batch exists to fill"
            assert all("s" in text for text in seen)


    @pytest.mark.asyncio
    async def test_the_throughput_figure_counts_what_is_being_withheld(self, mocker):
        """The deltas ARRIVE during a hold; it is the renderer that waits. A
        rate fed from drawn rows would read zero for the whole table."""
        clock = _Clock()
        mocker.patch("tui.app.monotonic", clock)
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 24)) as pilot:
            app._busy = True
            for delta in TABLE_DELTAS:
                clock.advance(0.5)
                app.post_message(LoopEventMessage(LoopEvent(token_delta=delta)))
            await pilot.pause()

            assert "tok/s" in _subtitle(app), \
                "no throughput figure during a table hold"


    @pytest.mark.asyncio
    async def test_the_prompt_border_shows_uptime_before_any_turn(self, mocker):
        """Uptime is the half that says the shell is alive when nothing is
        running -- and the border TITLE stays the placeholder, which is why
        the subtitle was free to take."""
        clock = _Clock()
        mocker.patch("tui.app.monotonic", clock)
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 24)) as pilot:
            clock.advance(300.0)
            app._refresh_meter()
            await pilot.pause()

            assert _subtitle(app) == "up 5m"
            assert app.query_one("#prompt", PromptInput).border_title == \
                "Message, or /help"


    @pytest.mark.asyncio
    async def test_the_prompt_hint_renders_once_on_the_frame(self):
        """`TextArea` renders its native `placeholder` reactive inside the box
        when empty, so assigning the hint to both it and `border_title` drew
        "Message, or /help" twice -- frame and text. The border title is the
        only placeholder this box has; the reactive stays at its default."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            prompt = app.query_one("#prompt", PromptInput)

            assert prompt.text == ""
            assert prompt.border_title == "Message, or /help"
            assert prompt.placeholder == "", \
                "the hint is assigned where TextArea draws it a second time"


    @pytest.mark.asyncio
    async def test_a_modal_does_not_count_toward_the_turn(self, mocker):
        """Read off the SCREEN STACK, so every modal counts including ones
        added after this batch -- textual's on_screen_suspend does not reach
        the App (measured), but the stack depth does."""
        clock = _Clock()
        mocker.patch("tui.app.monotonic", clock)
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 24)) as pilot:
            app._busy = True
            clock.advance(2.0)
            app._refresh_meter()

            app.push_screen(ConfirmScreen("Title", "Body", "Yes"))
            await pilot.pause()
            app._refresh_meter()
            clock.advance(30.0)          # thirty seconds reading the modal
            app._refresh_meter()
            app.pop_screen()
            await pilot.pause()
            # Observed HERE rather than after the advance below. The pause is
            # not a tick -- the 0.4s timer has not come round in test time --
            # so the refresh that sees the stack back at one is this call, and
            # writing the assertion the other way round measures how long the
            # test waited rather than what the meter does.
            app._refresh_meter()
            clock.advance(1.0)
            app._refresh_meter()

            assert app._meter.elapsed(clock.now) == pytest.approx(3.0, abs=0.01), \
                "time spent waiting on a human was counted against the model"


# -- the four exits ---------------------------------------------------------


class TestTheBusyFlagIsTheClock:
    """The four exits from a turn, and the one flag that starts and
    stops the clock behind them.
    """

    def test_the_busy_flag_is_the_only_way_to_move_the_clock(self):
        """Batch 60's shape, one layer up: `_busy` is written at eleven sites
        with FOUR distinct turn exits, and a clock started at one and stopped
        at another leaks. The property is the funnel -- so what has to be
        pinned is that nothing writes the backing field around it.

        Source-level, because no behaviour can see the difference until the
        fifth exit is added and forgets to call the meter.
        """
        import ast
        import inspect

        import tui.app

        tree = ast.parse(inspect.getsource(tui.app))
        stores = [node for node in ast.walk(tree)
                  if isinstance(node, ast.Attribute)
                  and node.attr == "_busy_state"
                  and isinstance(node.ctx, ast.Store)]
        assert len(stores) == 2, (
            "_busy_state is written at %d sites; it may be assigned only in "
            "__init__ and in the property setter, or a turn exit can stop the "
            "clock without the meter hearing about it" % len(stores))

        setters = [node for node in ast.walk(tree)
                   if isinstance(node, ast.FunctionDef) and node.name == "_busy"]
        assert len(setters) == 2, "expected the _busy getter and setter"


    @pytest.mark.asyncio
    async def test_setting_busy_starts_and_stops_the_clock(self, mocker):
        """The behavioural half of the test above. All four exits clear
        `_busy`, so proving the setter proves the four."""
        clock = _Clock()
        mocker.patch("tui.app.monotonic", clock)
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 24)) as pilot:
            assert app._meter.running is False
            app._busy = True
            assert app._meter.running is True
            clock.advance(12.0)
            app._busy = False
            await pilot.pause()

            assert app._meter.running is False
            assert app._last_turn_elapsed == pytest.approx(12.0)


    @pytest.mark.asyncio
    async def test_a_repeated_busy_assignment_does_not_restart_the_clock(self, mocker):
        """`_busy = True` is assigned twice on at least one path."""
        clock = _Clock()
        mocker.patch("tui.app.monotonic", clock)
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 24)) as pilot:
            app._busy = True
            clock.advance(5.0)
            app._busy = True
            clock.advance(5.0)
            app._busy = False
            await pilot.pause()

            assert app._last_turn_elapsed == pytest.approx(10.0)


# -- the line that says it is done ------------------------------------------


class TestTheLineThatSaysItIsDone:
    """What a finished turn prints, and what it says about how long it
    took.
    """

    @pytest.mark.asyncio
    async def test_a_finished_turn_says_how_long_it_took(self, mocker, _mocked_loop):
        """The reported problem in one assertion: when the turn ends, the
        transcript says so."""
        clock = _Clock()
        mocker.patch("tui.app.monotonic", clock)
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 24)) as pilot:
            app.query_one("#prompt").value = "hello"
            await pilot.press("enter")
            assert await settle(pilot, lambda: app._busy is False), \
                "the turn never finished"

            lines = [text for role, text in app._transcript._entries
                     if role == "system" and text.startswith("took ")]
            assert lines, "nothing in the transcript says the turn ended"


    @pytest.mark.asyncio
    async def test_the_completion_line_makes_no_token_claim_without_usage(self, mocker):
        """Twelve of the fifteen configured providers report no usage on a
        streaming call (D21). Printing `0 tokens out` there would say the
        model wrote nothing."""
        clock = _Clock()
        mocker.patch("tui.app.monotonic", clock)
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 24)) as pilot:
            app._busy = True
            clock.advance(3.0)
            app._busy = False
            app._write_turn_time()
            await pilot.pause()

            line = [t for r, t in app._transcript._entries if r == "system"][-1]
            assert line == "took 3.0s"
            assert "token" not in line


    @pytest.mark.asyncio
    async def test_the_exact_count_comes_from_the_output_instrument(self, mocker):
        """NOT turn_billed_tokens (a spend meter, which counts the prompt
        again every step) and NOT turn_new_tokens (a size meter, which adds
        the input deltas a tool-using turn brings in)."""
        clock = _Clock()
        mocker.patch("tui.app.monotonic", clock)
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 24)) as pilot:
            response = make_model_response(text="done")
            response.turn_billed_tokens = 99999
            response.turn_new_tokens = 5000
            response.turn_output_tokens = 400

            app._busy = True
            app.post_message(LoopEventMessage(
                LoopEvent(final_response=response, stop_reason="complete")))
            await pilot.pause()
            clock.advance(10.0)
            app._busy = False
            app._write_turn_time()
            await pilot.pause()

            line = [t for r, t in app._transcript._entries if r == "system"][-1]
            assert line == "took 10.0s · 400 tokens out · 40 tok/s", line


    @pytest.mark.asyncio
    async def test_the_wake_turns_count_and_the_session_wait_does_not(
            self, mocker):
        """ROADMAP_v3 §97 (UF1). A turn held open for its background
        sessions ends with ONE line, after every wake turn. The line kept
        only the last wake turn's count and divided it by a time that
        included every second spent waiting between them."""
        from tui.app import SessionWait

        clock = _Clock()
        mocker.patch("tui.app.monotonic", clock)
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 24)) as pilot:
            answer = make_model_response(text="started it")
            answer.turn_output_tokens = 300
            woke = make_model_response(text="it finished")
            woke.turn_output_tokens = 100

            app._busy = True
            app.post_message(LoopEventMessage(
                LoopEvent(final_response=answer, stop_reason="complete")))
            await pilot.pause()
            clock.advance(2.0)
            app.post_message(SessionWait(True))
            await pilot.pause()
            clock.advance(60.0)              # the session runs
            app.post_message(SessionWait(False))
            await pilot.pause()
            app.post_message(LoopEventMessage(
                LoopEvent(final_response=woke, stop_reason="complete")))
            await pilot.pause()
            clock.advance(2.0)
            app._busy = False
            app._write_turn_time()
            await pilot.pause()

            line = [t for r, t in app._transcript._entries if r == "system"][-1]
            # took: all 64 seconds. The rate: 400 tokens over the 4
            # seconds that were not the wait.
            assert line == "took 1m04s · 400 tokens out · 100 tok/s", line


    @pytest.mark.asyncio
    async def test_a_count_left_by_a_turn_with_no_line_does_not_carry(
            self, mocker):
        """§97 (UF1). Summing needs a start: the count is cleared when a
        turn starts, so one whose line was never written cannot join the
        next turn's."""
        clock = _Clock()
        mocker.patch("tui.app.monotonic", clock)
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 24)) as pilot:
            app._turn_output_tokens = 999
            response = make_model_response(text="done")
            response.turn_output_tokens = 400

            app._busy = True
            app.post_message(LoopEventMessage(
                LoopEvent(final_response=response, stop_reason="complete")))
            await pilot.pause()
            clock.advance(10.0)
            app._busy = False
            app._write_turn_time()
            await pilot.pause()

            line = [t for r, t in app._transcript._entries if r == "system"][-1]
            assert line == "took 10.0s · 400 tokens out · 40 tok/s", line


    @pytest.mark.asyncio
    async def test_a_running_tool_leaves_the_completion_rate_too(
            self, mocker):
        """§97 (UF1): batch 118 took tool time out of the live figure
        only; the completion line divided by `took`."""
        clock = _Clock()
        mocker.patch("tui.app.monotonic", clock)
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 24)) as pilot:
            response = make_model_response(text="done")
            response.turn_output_tokens = 500

            app._busy = True
            clock.advance(2.0)
            app._meter.set_tool_running(1, clock())
            clock.advance(120.0)             # a two-minute tool
            app._meter.set_tool_running(-1, clock())
            app.post_message(LoopEventMessage(
                LoopEvent(final_response=response, stop_reason="complete")))
            await pilot.pause()
            clock.advance(3.0)
            app._busy = False
            app._write_turn_time()
            await pilot.pause()

            line = [t for r, t in app._transcript._entries if r == "system"][-1]
            assert line == "took 2m05s · 500 tokens out · 100 tok/s", line

    @pytest.mark.asyncio
    async def test_nothing_is_said_when_no_turn_was_running(self, mocker):
        """`_busy` is cleared on paths where it was never set -- a starter's
        early-return error branch. A `took 0.0s` line under an error message
        is noise."""
        clock = _Clock()
        mocker.patch("tui.app.monotonic", clock)
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 24)) as pilot:
            before = len(app._transcript._entries)
            app._write_turn_time()
            await pilot.pause()

            assert len(app._transcript._entries) == before


# -- the animations setting -------------------------------------------------


class TestTheAnimationsSetting:
    """Animations off means no ticking timer, not a timer that ticks
    invisibly.
    """

    @pytest.mark.asyncio
    async def test_animations_off_creates_no_ticking_timer(self, mocker):
        """RavenPanel's rule. The figures still update on every loop event --
        which is what keeps them live through a table hold either way -- so
        what the setting actually costs is movement during the two silences a
        delta cannot cover: a long tool call, and pre-first-token latency."""
        clock = _Clock()
        mocker.patch("tui.app.monotonic", clock)
        app = VenastineApp("ANTHROPIC", "test-model",
                           {"tui": {"animations": False}})
        async with app.run_test(size=(84, 24)) as pilot:
            assert app._meter_timer is None

            app._busy = True
            clock.advance(1.0)
            app.post_message(LoopEventMessage(
                LoopEvent(token_delta="| a | b |\n")))
            await pilot.pause()

            assert _subtitle(app), "the figures need an event route as well"


    @pytest.mark.asyncio
    async def test_the_tick_runs_only_while_a_turn_does(self, mocker):
        """A 0.4s tick against an idle shell is the redraw loop
        RavenPanel.pause_animation exists to avoid."""
        clock = _Clock()
        mocker.patch("tui.app.monotonic", clock)
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 24)) as pilot:
            assert app._meter_timer is not None
            assert app._meter_timer._active.is_set() is False

            app._busy = True
            await pilot.pause()
            assert app._meter_timer._active.is_set() is True

            app._busy = False
            await pilot.pause()
            assert app._meter_timer._active.is_set() is False


def _bare_app():
    """An app object with just enough of one to run a command handler.

    `VenastineApp.__new__` with a recording transcript, the same seam four
    other classes in this file already use: a slash-command handler touches
    the transcript, `_busy`, `push_screen` and nothing else, and standing a
    whole Textual app up for each case costs seconds apiece.
    """
    app = VenastineApp.__new__(VenastineApp)
    recorder = SimpleNamespace(systems=[], errors=[])
    recorder.write_system = recorder.systems.append
    recorder.write_error = recorder.errors.append
    # The BACKING field, not the property: `_transcript` is read-only and
    # falls back to a query against a screen a bare app does not have.
    app._transcript_widget = recorder
    app._busy_state = False
    app._pending_restart = None
    app._research_is_running = lambda: False
    app.push_screen = MagicMock()
    app.restart_for_config = MagicMock()
    app.provider_name = "ANTHROPIC"
    app.model = "test-model"
    return app


# ---------------------------------------------------------------------------
# ---- /config (batch 84) ---------------------------------------------------
# ---------------------------------------------------------------------------


class TestTheConfigPanelIsTheCommandPanel:
    """The whole point of routing this through `matching()`: there is one
    suggestion mechanism, and `/config` is the first command to use its
    argument half. Nothing about the panel changed, so what these assert is
    that the ROWS are shaped the way the panel already draws."""

    def test_a_space_after_config_offers_the_catalogue(self):
        rows = commands.matching("/config ")
        assert len(rows) == len(config_edit.catalogue())
        assert rows[0].name.startswith("config "), (
            "a row's name is the whole line after the slash, because that "
            "is what the panel draws and what completion writes back")

    def test_a_space_after_any_other_command_still_offers_nothing(self):
        """The contract `test_a_space_ends_it_at_either_end` pins, kept by
        making the argument half opt-in per command rather than general."""
        assert commands.matching("/copy ") == []
        assert commands.matching("/copy last") == []
        assert commands.matching("/help ") == []

    def test_a_prefix_narrows_the_keys(self):
        names = [row.name for row in commands.matching("/config max_st")]
        assert names == ["config max_steps"]

    def test_each_tool_is_one_row(self):
        """One word for each tool (ROADMAP_v4 §177, CV4), where two tables
        had two rows for one tool and `shell` alone could not say which."""
        names = [row.name for row in commands.matching("/config tools.")]
        assert len(names) == 34
        assert names.count("config tools.shell") == 1

    def test_a_tool_offers_the_words_it_takes(self):
        assert [row.name for row in commands.matching("/config tools.read ")
                ] == ["config tools.read allowed", "config tools.read ask",
                      "config tools.read disabled"]

    def test_a_closed_vocabulary_is_offered_as_values(self):
        rows = commands.matching("/config shell_approval_mode ")
        assert [row.name for row in rows] == [
            "config shell_approval_mode always",
            "config shell_approval_mode tiered",
            "config shell_approval_mode classified",
            "config shell_approval_mode contained",
            "config shell_approval_mode never"]
        rows = commands.matching("/config shell_approval_mode n")
        assert [row.name for row in rows] == [
            "config shell_approval_mode never"]

    def test_a_free_form_value_is_offered_only_into_an_empty_slot(self):
        """A bug fix rather than a preference. `enter` completes while the
        panel is open, so a number offered against a half-typed number
        would be taken INSTEAD of it: with 32000 on offer, typing
        `/config max_output_tokens 3` and pressing enter to send would silently
        write 32000, because `32000` starts with `3`. (16000 and `1` until
        batch 302 moved the shipped figure.)"""
        assert [row.name for row in commands.matching("/config max_output_tokens ")] \
            == ["config max_output_tokens 32000"]
        assert commands.matching("/config max_output_tokens 3") == []
        assert commands.matching("/config max_output_tokens 18000") == []

    def test_a_table_offers_no_values(self):
        assert commands.matching("/config sites ") == []

    def test_a_list_offers_what_can_be_done_to_it(self):
        rows = commands.matching("/config read_only_commands ")
        assert [row.name for row in rows[:2]] == [
            "config read_only_commands add",
            "config read_only_commands remove"]

    def test_an_unknown_key_offers_nothing(self):
        assert commands.matching("/config not_a_key ") == []

    @pytest.mark.asyncio
    async def test_tab_completes_a_key_and_then_offers_its_values(self):
        """The two stages in one gesture. Completion appends a trailing
        space, and that space is what asks for the next stage."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            panel = app.query_one("#slash-suggest")
            prompt = app.query_one("#prompt")

            for key in "/config":
                await pilot.press(key if key != "/" else "slash")
            assert await settle(pilot, lambda: panel.display)
            await pilot.press("tab")
            assert await settle(pilot, lambda: prompt.value == "/config ")
            assert await settle(
                pilot, lambda: panel.display and len(panel._matches) > 100), (
                "completing the command name did not open the key list")

            # `shell_a`, not `shell_`: the catalogue is in FILE order and
            # `shell_binary` is written above `shell_approval_mode`, so the
            # shorter prefix highlights the wrong one of the two.
            for key in ("s", "h", "e", "l", "l", "_", "a"):
                await pilot.press(key)
            assert await settle(
                pilot,
                lambda: panel.chosen.name == "config shell_approval_mode")
            await pilot.press("tab")
            assert await settle(
                pilot, lambda: prompt.value == "/config shell_approval_mode ")
            assert await settle(
                pilot,
                lambda: [c.name for c in panel._matches] == [
                    "config shell_approval_mode always",
                    "config shell_approval_mode tiered",
                    "config shell_approval_mode classified",
                    "config shell_approval_mode contained",
                    "config shell_approval_mode never"])


class TestTheConfigCommandReports:
    def test_a_bare_config_opens_the_list(self):
        """ROADMAP_v4 §177 (CV16): every setting, with no name to know."""
        from tui.settings_screens import SettingsScreen

        app = _bare_app()
        _cmd_config(app, "")
        app.push_screen.assert_called_once()
        assert isinstance(app.push_screen.call_args[0][0], SettingsScreen)
        assert not app._transcript.errors

    def test_one_argument_explains_that_key(self):
        app = _bare_app()
        _cmd_config(app, "max_output_tokens")
        written = " ".join(app._transcript.systems)
        assert "max_output_tokens: 32000" in written
        assert "whole number, above 0" in written

    def test_an_unknown_key_points_at_the_nearest(self):
        app = _bare_app()
        _cmd_config(app, "max_out")
        assert "Did you mean max_output_tokens?" in " ".join(app._transcript.errors)

    def test_an_unknown_key_with_no_neighbour_says_how_to_browse(self):
        app = _bare_app()
        _cmd_config(app, "zzz")
        assert "Type /config to see them all" in " ".join(
            app._transcript.errors)


class TestAConfigEditedUnderTheSessionIsSaidNotLogged:
    """S08-02, batch 155. `config.py` binds at import and nothing
    re-reads the file (UN1), and `explain()` tells every container row to
    "Edit it in config.yaml" -- so the documented workflow leaves the
    process holding valid values over a file that has moved.

    THE CRASH THIS FINDING REPORTED IS ALREADY GONE. Batch 135 (S14-02)
    contains `dispatch()` at its call site, so every shape printed
    "/config failed. The error is in logs/app.log; the session is
    intact." -- true, and not an answer to "I just edited that file".
    What is asserted here is WHICH SENTENCE arrives, which is why none
    of these tests is a `pytest.raises`: not raising was never the
    difficult part.
    """

    def _file_without(self, tmp_path, monkeypatch, key):
        """A copy of config.yaml with `key:` deleted, and the module
        pointed at it. The schema cache is deliberately NOT reloaded:
        `config.py` validated the real file at import and nothing
        re-reads it, which is the production state the finding is about.
        """
        text, _ = config_edit.read_text()
        target = tmp_path / "config.yaml"
        target.write_text(
            "\n".join(line for line in text.split("\n")
                      if not line.startswith(key + ":")),
            encoding="utf-8", newline="")
        monkeypatch.setattr("config_schema.CONFIG_PATH", str(target))
        config_edit.forget_document()
        return target

    def test_one_argument_says_the_file_moved(self, tmp_path, monkeypatch):
        target = self._file_without(tmp_path, monkeypatch, "max_output_tokens")
        app = _bare_app()

        _cmd_config(app, "max_output_tokens")

        written = " ".join(app._transcript.errors)
        assert str(target) in written
        assert "max_output_tokens" in written
        assert "relaunch" in written.lower()
        assert not app._transcript.systems, (
            "the command printed part of an answer before failing")

    def test_a_bare_config_says_the_file_moved(self, tmp_path, monkeypatch):
        """And says it ONCE, and says nothing else. The count is the
        first thing this handler reads, so a file it cannot read has to
        stop the command rather than preface it -- zero errors would mean
        the handler raised and the generic sentence arrived instead."""
        target = self._file_without(tmp_path, monkeypatch, "max_output_tokens")
        app = _bare_app()

        _cmd_config(app, "")

        assert len(app._transcript.errors) == 1, app._transcript.errors
        assert str(target) in app._transcript.errors[0]
        assert not app._transcript.systems

    def test_the_panel_offers_nothing_without_logging_a_traceback(
            self, tmp_path, monkeypatch, caplog):
        """What `_config_rows`'s own narrow clause is for, now that batch
        135 contains the completer one layer out. Driven through the REAL
        registry, because the difference is which handler catches it:
        before batch 155 a removed key raised `KeyError` straight past
        this clause into `CommandRegistry.matching`, which caught it and
        wrote a traceback to app.log -- per keystroke, while someone
        edited the file in another window."""
        self._file_without(tmp_path, monkeypatch, "max_output_tokens")

        with caplog.at_level(logging.ERROR, logger="core.commands"):
            rows = commands.matching("/config max_")

        assert rows == []
        assert not [record for record in caplog.records if record.exc_info], (
            "a traceback per keystroke over a file someone is editing")

    def test_an_untouched_copy_still_answers(self, tmp_path, monkeypatch):
        """The control. Every test above redirects CONFIG_PATH, so
        without this one they would all pass against a redirect that
        never worked."""
        text, _ = config_edit.read_text()
        target = tmp_path / "config.yaml"
        target.write_text(text, encoding="utf-8", newline="")
        monkeypatch.setattr("config_schema.CONFIG_PATH", str(target))
        config_edit.forget_document()
        app = _bare_app()

        _cmd_config(app, "max_output_tokens")

        assert "max_output_tokens: 32000" in " ".join(app._transcript.systems)
        assert not app._transcript.errors


class TestWhatIsPendingIsVisible:
    """Batch 85. A write moves the file and leaves the session running the
    old value until a restart, so `/config` has to be able to say which of
    the two it is showing."""

    def _row(self, **kwargs):
        defaults = dict(name="max_output_tokens", kind="scalar",
                        values="whole number, above 0",
                        in_file=18000, in_session=16000, authority=False)
        defaults.update(kwargs)
        return config_edit.KeyRow(**defaults)

    def test_a_bare_config_lists_the_pending_changes(self, mocker):
        """Over the list, by the value each has now: the list is where they
        would be undone."""
        mocker.patch("config_edit.pending_changes", return_value=[
            self._row(),
            self._row(name="tools.read", values="disabled | ask | allowed",
                      in_file="ask", in_session="disabled", authority=True)])
        written = _config_pending_lines()
        assert any("2 change(s) written" in line for line in written)
        assert "  max_output_tokens: 16000 → 18000" in written
        assert "  tools.read: disabled → ask" in written

    def test_nothing_is_said_when_nothing_is_pending(self, mocker):
        mocker.patch("config_edit.pending_changes", return_value=[])
        assert _config_pending_lines() == []

    def test_the_value_stage_offers_what_the_file_says(self, mocker):
        """Not what the session is running. Offering `replaces 16000` over a
        file that already says 18000 is the drift this batch is about."""
        mocker.patch("config_edit.find", return_value=self._row())
        rows = _config_rows("max_output_tokens ")
        assert [row.name for row in rows] == ["config max_output_tokens 18000"]
        assert rows[0].summary == "what the file says"

    def test_a_pending_row_says_so_in_the_panel(self, mocker):
        """One word, because the panel gives an entry two rendered rows and
        drops the rest. The sentence is `explain()`'s job."""
        row = self._row()
        assert "now 18000" in row.summary
        assert "pending restart" in row.summary

    def test_the_panel_names_a_remembered_model(self):
        """The store fact, unvalidated: staleness and provider checks belong
        to mount, which alone knows the flags that outrank them. The row is
        labelled remembered rather than running, so it stays true however
        the session resolved; `_cmd_config` turns it into the authoritative
        sentence."""
        from tui import preferences

        assert preferences.remember_model(
            "OPENROUTER", "nex", None, None) is True
        rows = _config_rows("default_model")
        assert any("remembered OPENROUTER | nex" in row.summary
                   for row in rows)

    def test_explaining_model_name_names_the_running_pair(self):
        from tui import preferences

        assert preferences.remember_model(
            "OPENROUTER", "nex", None, None) is True
        app = _bare_app()
        app.provider_name, app.model = "OPENROUTER", "nex"
        _cmd_config(app, "default_model")
        written = " ".join(app._transcript.systems)
        assert "running OPENROUTER | nex" in written
        assert "remembered with /model" in written

    def test_explaining_model_name_says_when_the_pair_is_dormant(self):
        """The bare app never mounted, so it runs its constructed pair
        rather than the stored one -- the same dormant shape a stale store,
        a missing provider or a pinned launch produces."""
        from tui import preferences

        assert preferences.remember_model(
            "OPENROUTER", "nex", None, None) is True
        app = _bare_app()
        _cmd_config(app, "default_model")
        written = " ".join(app._transcript.systems)
        assert "stored, but this session is not running it" in written


class TestWritingThroughTheCommand:
    """The handler's half. The writer itself is tested in
    tests/test_config_edit.py; what matters here is which path a key takes
    and that a refusal writes nothing."""

    def test_a_refused_value_names_the_key_and_writes_nothing(self, mocker):
        write = mocker.patch("config_edit.write")
        app = _bare_app()
        _cmd_config(app, "max_output_tokens -5")
        assert "max_output_tokens" in " ".join(app._transcript.errors)
        write.assert_not_called()

    def test_an_ordinary_key_is_written_without_a_modal(self, mocker):
        write = mocker.patch("config_edit.write")
        app = _bare_app()
        _cmd_config(app, "max_output_tokens 18000")
        write.assert_called_once()
        app.push_screen.assert_called_once()
        assert "Restart now?" == app.push_screen.call_args[0][0]._title
        written = " ".join(app._transcript.systems)
        assert "max_output_tokens is now 18000" in written
        assert "was 32000" in written

    def test_an_authority_key_asks_first_and_says_what_it_permits(self,
                                                                  mocker):
        """The compensating control for letting a slash command reach these
        at all. The body names THIS key's effect, which is what makes it a
        decision rather than a dialog to dismiss."""
        write = mocker.patch("config_edit.write")
        app = _bare_app()
        _cmd_config(app, "shell_approval_mode never")
        write.assert_not_called()

        screen = app.push_screen.call_args[0][0]
        assert screen._title == "Change shell_approval_mode?"
        assert "without asking" in screen._body
        assert "now:  tiered" in screen._body
        assert "after: never" in screen._body

        app.push_screen.call_args[0][1](True)
        write.assert_called_once()

    def test_declining_the_authority_modal_writes_nothing(self, mocker):
        write = mocker.patch("config_edit.write")
        app = _bare_app()
        _cmd_config(app, "tools.read ask")
        app.push_screen.call_args[0][1](False)
        write.assert_not_called()
        assert "Nothing written." in app._transcript.systems

    def test_turning_the_proxy_setting_on_warns_and_writes(self, mocker):
        """The one authority key that does not stop to ask, by the owner's
        choice: the sentence its confirmation would have shown is a warning,
        and the only window is the restart every key offers."""
        write = mocker.patch("config_edit.write")
        app = _bare_app()
        _cmd_config(app, "sandbox_pass_proxy true")
        write.assert_called_once()
        said = " ".join(app._transcript.errors)
        assert said.startswith("Warning: sandbox_pass_proxy decides")
        assert "user name and password" in said
        app.push_screen.assert_called_once()
        assert "Restart now?" == app.push_screen.call_args[0][0]._title

    def test_turning_the_proxy_setting_off_says_nothing_extra(
            self, mocker, tmp_path, monkeypatch):
        import pathlib

        import config_edit
        import config_schema

        text = pathlib.Path(config_schema.CONFIG_PATH).read_text(encoding="utf-8")
        target = tmp_path / "config.yaml"
        target.write_text(text.replace("sandbox_pass_proxy: false",
                                       "sandbox_pass_proxy: true"),
                          encoding="utf-8")
        monkeypatch.setattr("config_schema.CONFIG_PATH", str(target))
        config_edit.forget_document()
        app = _bare_app()
        _cmd_config(app, "sandbox_pass_proxy false")
        assert app._transcript.errors == []
        assert "sandbox_pass_proxy: false" in target.read_text(
            encoding="utf-8")
        app.push_screen.assert_called_once()
        assert "Restart now?" == app.push_screen.call_args[0][0]._title

    def test_a_value_that_is_already_set_writes_nothing(self, mocker):
        write = mocker.patch("config_edit.write")
        app = _bare_app()
        _cmd_config(app, "max_output_tokens 32000")
        write.assert_not_called()
        assert any("already" in line for line in app._transcript.systems)

    def test_an_unwritable_file_says_so_and_does_not_offer_a_restart(self,
                                                                     mocker):
        mocker.patch("config_edit.write", side_effect=OSError("read-only"))
        app = _bare_app()
        _cmd_config(app, "max_output_tokens 18000")
        assert "could not be written" in " ".join(app._transcript.errors)
        app.push_screen.assert_not_called()


class TestTheConfigSurfaceContainsItsFailures:
    """Batch 87. Two paths into `config_edit` run where an exception is not
    an error message but a dead app."""

    def test_an_unwritable_install_is_reported_not_raised(self, mocker):
        """A global npm prefix owned by root: validating writes a candidate
        beside config.yaml and cannot. This used to escape into Textual's
        message handler on the first /config write of the session."""
        mocker.patch("config_edit.propose",
                     side_effect=OSError(13, "Permission denied"))
        app = _bare_app()
        _cmd_config(app, "max_output_tokens 18000")
        assert any("could not be validated" in line
                   for line in app._transcript.errors)

    def test_the_panel_offers_nothing_rather_than_crashing(self, mocker):
        """`_config_rows` runs on every keystroke, and the catalogue parses
        config.yaml -- which raises if the file is deleted, locked by an
        editor or saved as UTF-16 mid-session."""
        mocker.patch("config_edit.matching",
                     side_effect=ValueError("config.yaml is not valid UTF-8"))
        assert _config_rows("max") == []


class TestTheRestartWaitsForTheRightThings:
    def test_a_research_run_started_while_the_modal_was_open_is_refused(
            self, mocker):
        """The check ran once, BEFORE push_screen; the callback then only
        read `_busy`, which covers a research run too -- so a pipeline
        started while the modal was open got waited on, which is exactly
        what this refuses to do."""
        mocker.patch("config_edit.write")
        app = _bare_app()
        _cmd_config(app, "max_output_tokens 18000")
        # The run starts while the modal is open -- `_bare_app` hands out a
        # plain lambda, so this replaces it rather than setting return_value.
        app._research_is_running = lambda: True
        app._busy_state = True
        app.push_screen.call_args[0][1](True)
        app.restart_for_config.assert_not_called()
        assert app._pending_restart is None, (
            "a restart queued behind a research run arrives long after the "
            "question has scrolled away")
        assert any("research run is in flight" in line
                   for line in app._transcript.systems)

    def test_an_idle_shell_restarts_straight_away(self, mocker):
        mocker.patch("config_edit.write")
        app = _bare_app()
        _cmd_config(app, "max_output_tokens 18000")
        app.push_screen.call_args[0][1](True)
        app.restart_for_config.assert_called_once_with("max_output_tokens")

    def test_a_turn_in_flight_queues_the_restart(self, mocker):
        mocker.patch("config_edit.write")
        app = _bare_app()
        app._busy_state = True
        _cmd_config(app, "max_output_tokens 18000")
        app.push_screen.call_args[0][1](True)
        app.restart_for_config.assert_not_called()
        assert app._pending_restart == "max_output_tokens"
        assert any("when this turn finishes" in line
                   for line in app._transcript.systems)

    def test_a_research_run_is_not_queued_behind(self, mocker):
        """A turn is seconds and queueing behind it is reasonable. A
        pipeline run is minutes, and a restart queued behind one arrives
        long after the question scrolled away."""
        mocker.patch("config_edit.write")
        app = _bare_app()
        app._research_is_running = lambda: True
        _cmd_config(app, "max_output_tokens 18000")
        app.push_screen.assert_not_called()
        assert app._pending_restart is None
        assert any("research run is in flight" in line
                   for line in app._transcript.systems)

    def test_declining_the_restart_says_when_it_applies(self, mocker):
        mocker.patch("config_edit.write")
        app = _bare_app()
        _cmd_config(app, "max_output_tokens 18000")
        app.push_screen.call_args[0][1](False)
        app.restart_for_config.assert_not_called()
        assert any("next launch" in line for line in app._transcript.systems)

    def test_cancel_restart_drops_a_queued_one(self):
        app = _bare_app()
        app._pending_restart = "max_output_tokens"
        _cmd_config(app, "--cancel-restart")
        assert app._pending_restart is None
        assert any("cancelled" in line.lower()
                   for line in app._transcript.systems)

    def test_cancel_restart_with_nothing_queued_says_so(self):
        app = _bare_app()
        _cmd_config(app, "--cancel-restart")
        assert "No restart is queued." in app._transcript.errors

    @pytest.mark.asyncio
    async def test_the_queued_restart_fires_when_the_turn_ends(self, mocker):
        """Through the `_busy` setter, which is the one funnel every turn
        exit already goes through -- four of them, in four different
        handlers."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            fired = mocker.patch.object(app, "restart_for_config")
            app._busy = True
            await pilot.pause()
            app._pending_restart = "max_output_tokens"

            app._busy = False
            await pump(pilot)
            fired.assert_called_once_with("max_output_tokens")
            assert app._pending_restart is None

    @pytest.mark.asyncio
    async def test_nothing_fires_without_a_queued_restart(self, mocker):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            fired = mocker.patch.object(app, "restart_for_config")
            app._busy = True
            await pilot.pause()
            app._busy = False
            await pump(pilot)
            fired.assert_not_called()

    @pytest.mark.asyncio
    async def test_the_request_carries_the_thread_on_screen(self):
        """So the relaunch reopens the conversation rather than starting an
        empty one beside it."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            thread = str(app.memory.thread_id)
            app.restart_for_config("max_output_tokens")
            await pilot.pause()
        request = app.return_value
        assert isinstance(request, config_edit.RestartRequest)
        assert request.key == "max_output_tokens"
        assert request.thread_id == thread

    @pytest.mark.asyncio
    async def test_a_session_with_no_thread_yet_asks_for_none(self):
        """`ConversationMemory` is built on the first message, and `/new`
        leans on that -- twice in a row leaves nothing behind. A restart
        before anything was said has no conversation to reopen, and naming
        one would write the empty thread `/new` exists not to write."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            assert app._memory is None
            app.restart_for_config("max_output_tokens")
            await pilot.pause()
        assert app.return_value.thread_id is None

    @pytest.mark.asyncio
    async def test_the_pair_is_carried_only_when_a_flag_pinned_it(self):
        app = VenastineApp("ANTHROPIC", "test-model", {}, cli_pinned=False)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            app.restart_for_config("max_output_tokens")
            await pilot.pause()
        assert app.return_value.model is None

        pinned = VenastineApp("ANTHROPIC", "test-model", {}, cli_pinned=True)
        async with pinned.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            pinned.restart_for_config("max_output_tokens")
            await pilot.pause()
        assert pinned.return_value.model == "test-model"
        assert pinned.return_value.provider == "ANTHROPIC"


# ---------------------------------------------------------------------------
# ---- batch 114 (TECHNICAL_DEBT 30): the file's own scheduling shape -------
# ---------------------------------------------------------------------------


class TestThisFileIsGroupedForLoadscope:
    """Batch 114. Every test here is inside a class, and that is a
    SCHEDULING fact rather than a style one.

    `--dist loadscope` groups a test by its CLASS where it has one and by
    its MODULE where it does not, and a group is what gets handed to one
    worker. So every classless test in this file was one indivisible unit:
    183 functions, 292 node ids, a fifth of the suite's measured time, and
    the floor every other worker waited on. Gathering them into 41 classes
    along the section banners this file already had is the whole of
    TECHNICAL_DEBT 30.

    THIS TEST IS INSIDE A CLASS BECAUSE IT IS ITS OWN FIRST SUBJECT. It is
    the mirror of `test_storage_e2e.py::test_this_file_declares_no_test_class`,
    which forbids the opposite thing in the file next door for the opposite
    reason -- that file holds module-scoped fixtures, and a class there
    would ask for a second setup of them. No count here (batch 151,
    S19-01): this said "the suite's ONLY module-scoped fixture" and there
    have been two in that file since batch 110, which is why the rule is
    now gated for every file by
    `test_every_file_with_a_module_scoped_fixture_declares_no_test_class`
    rather than described by a number.
    """

    def test_every_test_here_is_inside_a_class(self):
        """A module-level test re-grows the group one commit at a time,
        and nothing says so until the floor is back."""
        import ast

        with open(__file__, encoding="utf-8") as handle:
            tree = ast.parse(handle.read())

        loose = [node.name for node in tree.body
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                 and node.name.startswith("test_")]

        assert not loose, (
            "these tests are at module level, so loadscope schedules them "
            "as ONE group with every other classless test in this file, "
            "whatever the worker count:\n  "
            + "\n  ".join(loose)
            + "\nPut each one in a Test class -- the section banner it "
              "sits under names the class it belongs to."
        )

# ---------------------------------------------------------------------------
# ---- TECHNICAL_DEBT 38 (batch 118): what reaches the meter ----------------
# ---------------------------------------------------------------------------

class TestTheMeterSeesEverythingTheModelGenerated:
    """The wiring half, which is where the defect was. `tui/meters.py`
    could always count whatever it was handed; `tui/app.py` handed it
    `token_delta` and nothing else, so a turn that thought for a minute and
    called two tools showed `~0 tok/s`.

    These post the events directly, the way
    `test_loop_events_land_while_a_modal_is_open` already does, because
    what is under test is the handler and not a provider.
    """

    @pytest.mark.asyncio
    async def test_thinking_is_counted_as_output(self):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            app._meter.start(time.monotonic())
            before = app._meter._chars

            app.post_message(LoopEventMessage(
                LoopEvent(thinking_delta="x" * 120)))
            await settle(pilot, lambda: app._meter._chars > before)

            assert app._meter._chars - before == 120

    @pytest.mark.asyncio
    async def test_thinking_is_counted_with_the_display_turned_off(self):
        """`/thinking off` must not bring the bug back: the model generated
        those characters whether or not this app draws them, so the count
        sits OUTSIDE the `_show_thinking` branch."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            app._show_thinking = False
            app._meter.start(time.monotonic())
            before = app._meter._chars

            app.post_message(LoopEventMessage(
                LoopEvent(thinking_delta="y" * 80)))
            await settle(pilot, lambda: app._meter._chars > before)

            assert app._meter._chars - before == 80

    @pytest.mark.asyncio
    async def test_a_tool_call_pauses_the_rate_clock_and_counts_its_arguments(self):
        """Both halves of `tool_call_start`: the clock stops, and the
        arguments the model generated are counted. They never arrive as a
        delta -- `StreamToken` carries text, thinking or the final
        response -- so without this a large call is denominator with no
        numerator.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            app._meter.start(time.monotonic())
            before = app._meter._chars

            app.post_message(LoopEventMessage(LoopEvent(tool_call_start={
                "id": "c1", "name": "shell",
                "input": {"command": "ls -la"}})))
            await settle(pilot, lambda: app._meter._tool_depth > 0)

            assert app._meter._chars > before, (
                "the arguments the model generated were not counted")
            assert app._meter._tool_depth == 1

            app.post_message(LoopEventMessage(LoopEvent(tool_result={
                "id": "c1", "result": "ok"})))
            await settle(pilot, lambda: app._meter._tool_depth == 0)

    @pytest.mark.asyncio
    async def test_unserialisable_arguments_do_not_drop_the_event(self):
        """The count is an estimate; a tool whose params do not serialise
        is not a reason to lose the tool line or the clock."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            app._meter.start(time.monotonic())

            app.post_message(LoopEventMessage(LoopEvent(tool_call_start={
                "id": "c2", "name": "shell", "input": {"bad": {1, 2, 3}}})))
            await settle(pilot, lambda: app._meter._tool_depth > 0)

            assert app._meter._tool_depth == 1


class TestPreMountNoticesReachTheTranscript:
    """Batch 121. The third producer of #138's problem: main() learns
    something before this screen exists, and a print there is erased by
    Textual the moment it renders while TranscriptLogHandler attaches only
    at mount.

    #138 answered it by RECOMPUTING at mount and batch 87 by leaving a
    file. Neither works for "I created your mcp.json" or "something else
    is reading this terminal" -- facts about this launch that the app
    cannot rediscover -- so these travel as an argument.
    """

    @pytest.mark.asyncio
    async def test_a_notice_from_before_the_screen_existed_is_written(
            self, mocker):
        from tui import widgets

        written = []
        mocker.patch.object(widgets.Transcript, "write_system",
                            side_effect=lambda self, t: written.append(str(t)),
                            autospec=True)

        app = VenastineApp("ANTHROPIC", "test-model", {}, startup_notices=[
            "[mcp] created /somewhere/mcp.json -- your own MCP servers go "
            "in this file"])
        async with app.run_test() as pilot:
            await pilot.pause()

        assert any("created /somewhere/mcp.json" in line for line in written), (
            "the line main() could not print did not reach the one place a "
            "user reads: %r" % (written,))

    @pytest.mark.asyncio
    async def test_the_list_is_copied_rather_than_held(self, mocker):
        """main() appends to it right up to the run() call -- the
        could-not-free-the-terminal warning is the last thing added -- so a
        held reference would render whatever the list ended as, which is a
        different bug for every future producer."""
        from tui import widgets

        written = []
        mocker.patch.object(widgets.Transcript, "write_system",
                            side_effect=lambda self, t: written.append(str(t)),
                            autospec=True)

        notices = ["[mcp] the one that was passed"]
        app = VenastineApp("ANTHROPIC", "test-model", {},
                           startup_notices=notices)
        notices.append("[mcp] appended after the app was built")

        async with app.run_test() as pilot:
            await pilot.pause()

        joined = " ".join(written)
        assert "the one that was passed" in joined
        assert "appended after the app was built" not in joined

    @pytest.mark.asyncio
    async def test_no_notices_is_silent(self, mocker):
        """The healthy case, and it is the common one: nothing was created
        and the terminal was free. An empty list must add no line at all,
        not a blank one -- `_startup_warnings` sets that precedent."""
        from tui import widgets

        written = []
        mocker.patch.object(widgets.Transcript, "write_system",
                            side_effect=lambda self, t: written.append(str(t)),
                            autospec=True)

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()

        assert not [line for line in written if "[mcp]" in line
                    or "[warning]" in line], written
        assert "" not in written, "an empty notice list wrote a blank line"


# ===========================================================================
# ---- AC3's sibling: a raising COMMAND must not kill the app ---------------
# ===========================================================================

class TestARaisingCommandDoesNotKillTheApp:
    """AC3 one layer up.

    This file's own statement of AC3 is *"a tool call that raises must not
    kill the app"*, and `dispatch()` gives the tool layer that property --
    `AGENTS.md`: "A raising tool must not kill the run. `dispatch()` wraps
    the handler call and turns any exception into `{"error": ...}`". The
    layer ABOVE had none of it: `CommandRegistry.dispatch` ended in a bare
    `command.handler(app, args)` and its one production caller had no `try`,
    on the UI thread inside a message handler -- so any handler exception
    reached Textual's `_handle_exception` and exited the whole application,
    taking the transcript, the thread view and the session with it.

    Reachable by one mistyped line in a file a PROJECT ships, which is why
    it blocked the merge rather than waiting: a non-string element in
    `additional_tools` parses clean, because only `isinstance(tools, list)`
    is checked, and then crashes `/skill` with an `AttributeError`.

    THE REGISTRY IS LEFT AS IT WAS FOUND. `_commands` and `_aliases` are
    module-global on the one shared `registry`, and under `--dist loadscope`
    every test in this file runs in the same process -- so a probe command
    left behind would be offered by `/help` and by the suggestion panel in
    every later test, and `test_a_bare_slash_offers_everything_help_lists`
    would start disagreeing with itself for a reason nothing names.
    """

    @pytest.fixture
    def raising_command(self, monkeypatch):
        """Register `/probeboom`, whose handler raises S08's AttributeError,
        and take it back out again whatever the test does."""
        from core.commands import CATALOG, CommandSpec
        from tui.commands import SlashCommand

        monkeypatch.setitem(CATALOG, "probeboom", CommandSpec(
            "probeboom", "raises, for the containment test"))

        def _handler(app, args):
            # Exactly what a non-string `additional_tools` element produces.
            return [{"not": "a string"}][0].strip()

        commands.register(SlashCommand(
            "probeboom", "raises, for the containment test", _handler))
        try:
            yield "probeboom"
        finally:
            commands._commands.pop("probeboom", None)

    @pytest.mark.asyncio
    async def test_the_app_survives_and_the_transcript_says_so(
            self, raising_command):
        app = VenastineApp("ANTHROPIC", "test-model", {})
        errors = []
        async with app.run_test() as pilot:
            app._transcript.write_error = lambda text: errors.append(str(text))
            app.query_one("#prompt").value = "/probeboom"
            await pilot.press("enter")
            await pilot.pause()

            assert app.is_running, (
                "the app exited: a command handler's exception reached "
                "Textual's _handle_exception, which takes the whole "
                "application down")

        assert errors, "the raise was swallowed with nothing said on screen"
        assert "probeboom" in errors[0], errors
        assert "logs/app.log" in errors[0], (
            "the line should point at where the traceback went, since the "
            "handler logs it at ERROR through the redacting formatter")

    @pytest.mark.asyncio
    async def test_a_working_command_is_unaffected(self, raising_command):
        """The control. Containment that also swallowed the RETURN value
        would make every command report failure, and the assertion above
        cannot tell the difference -- `/help` writing to the transcript is
        what proves `dispatch` still ran and still reported handling it."""
        app = VenastineApp("ANTHROPIC", "test-model", {})
        errors = []
        async with app.run_test() as pilot:
            app._transcript.write_error = lambda text: errors.append(str(text))
            app.query_one("#prompt").value = "/help"
            await pilot.press("enter")
            await pilot.pause()
            assert app.is_running

        assert not errors, (
            "a command that works reported an error, so the containment is "
            "catching more than it should: %r" % errors)

    def test_a_raising_completer_offers_no_rows_instead_of_crashing(self):
        """`matching()` is the same exposure on a hotter path -- it calls
        `command.complete(rest)` once per KEYSTROKE, also on the UI thread.

        Contained inside `matching()` rather than at its call site, unlike
        `dispatch`: "offer nothing" is this function's own vocabulary and
        there is no policy for the shell to decide, where what a broken
        COMMAND does to the session is the shell's call.
        """
        from tui.commands import CommandRegistry, SlashCommand

        def _completer(rest):
            return [{"not": "a string"}][0].strip()

        local = CommandRegistry()
        local.register(SlashCommand(
            "probecomplete", "raises in its completer",
            lambda app, args: None, complete=_completer))

        assert local.matching("/probecomplete x") == []
        # The control: the same registry still completes a command whose
        # completer works, so the empty list above is the containment and
        # not `matching()` having stopped working.
        local.register(SlashCommand(
            "probefine", "completes fine", lambda app, args: None,
            complete=lambda rest: [SlashCommand(
                "probefine ok", "a row", lambda app, args: None)]))
        assert [row.name for row in local.matching("/probefine x")] == [
            "probefine ok"]

# ---------------------------------------------------------------------------
# ---- Batch 145: the lifecycle findings (S14-01, S14-03..S14-06) -----------
# ---------------------------------------------------------------------------
#
# Four of these are one sentence: the teardown work was installed on the
# funnel every DELIBERATE route out shares, and the involuntary routes do
# not share it. `exit()` is not on the crash path -- textual's
# `_handle_exception` reaches `_fatal_error()` -> `_close_messages_no_wait()`
# and never calls `App.exit()` -- and `_wait_for_sessions` read the one
# teardown flag that is set after the thing it was waiting on.


class _ChannelWatchingApp(VenastineApp):
    """Records every write to `_permission_channel`.

    The S14-03 guard has to sit AFTER the publication, and a test cannot
    tell that from the return value alone: a guard placed BEFORE the
    publication declines identically and leaves the race it was meant to
    close. So the seam is the field itself -- if the queue was published
    and the method still declined, the guard covers the publication.
    """

    @property
    def _permission_channel(self):
        return self._channel_value

    @_permission_channel.setter
    def _permission_channel(self, value):
        self._channel_writes.append(value)
        self._channel_value = value


def _bare_modal_app(call_from_thread, cls=VenastineApp):
    """A VenastineApp with only what `_blocking_modal` touches.

    The `__new__` pattern tui/app.py's own comment says three test files
    already use. A mounted app cannot be driven here: the subject is what
    happens when the marshal into the UI thread FAILS, and a running app is
    precisely the state in which it does not.
    """
    from tui import meters

    app = cls.__new__(cls)
    app._channel_writes = []
    app._channel_value = None
    app._permission_channel = None
    app._meter = meters.TurnMeter()
    app.call_from_thread = call_from_thread
    return app


class _StillSpinning(Exception):
    """Raised BY the session stub to say the wait loop never returned.

    The loop is driven on the calling thread, so "it did not stop" has to be
    something the stub does rather than something a test waits for. A thread
    and a sleep were the first cut and both are worse: the real
    `wait_for_wake` blocks for up to a second and a stub that returns
    instantly makes this loop spin at full speed, so those tests left
    spinning threads behind and starved the process measuring them.
    """


class _StubSessions:
    """`shell_sessions.sessions` for `_wait_for_sessions`, holding one
    session that never finishes.

    `on_wait` is called with the wait count, so a test can set the thing it
    is measuring at an exact point in the loop rather than racing it.
    """

    def __init__(self, live=1, on_wait=None, give_up_after=20):
        self.closing = False
        self._live = live
        self._on_wait = on_wait
        self._give_up_after = give_up_after
        self.waits = 0

    def waited_on(self, owner):
        # Batch 265: what the wait loop counts since it stopped counting
        # interactive shells. The one session here is a background one.
        return self._live

    def pending(self, owner):
        return 0

    def suspended(self, owner):
        return False

    def wait_for_wake(self, owner, timeout=None, stop=None):
        self.waits += 1
        if self._on_wait is not None:
            self._on_wait(self.waits)
        if self.waits >= self._give_up_after:
            raise _StillSpinning(
                "the loop made %d wait_for_wake calls and never returned"
                % self.waits)
        return None


class TestACrashIsADismissalPathToo:
    """S14-01. ARCHITECTURE 4.16: "Every dismissal path must produce a
    boolean." Review f10 covered quitting; a crash is a dismissal too, and
    it was the uncovered one.
    """

    @pytest.mark.asyncio
    async def test_the_teardown_releases_the_blocked_worker(
            self, _mocked_loop, monkeypatch):
        """The worker parks in `channel.get(timeout=600)` on a NON-daemon
        executor thread, which holds `App.run()`; so a teardown that
        released nothing presented as a hang rather than an error.

        The assertion is on the PUT, for `_RecordingQueue`'s reason: the
        pump is gone by then, so nothing downstream of the release reports
        anything either way. And it is made AFTER the context exits,
        because `on_unmount` is part of leaving it.
        """
        _mocked_loop.patch("core.loop.registry.approval_needed",
                           return_value=True)
        _mocked_loop.patch("core.loop.registry.dispatch")
        monkeypatch.setattr("tui.app.queue.Queue", _RecordingQueue)

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "do a thing"
            await pilot.press("enter")
            assert await settle(
                pilot, lambda: isinstance(app.screen, PermissionScreen))
            channel = app._permission_channel
            assert channel is not None and channel.puts == []
            app._shutting_down = False     # as a crash leaves it

        assert channel.puts == [False], (
            "the app was torn down with the worker still parked on the "
            "permission channel")

    @pytest.mark.asyncio
    async def test_the_release_is_reachable_without_exit(self, _mocked_loop,
                                                         monkeypatch):
        """The half that distinguishes the fix from what shipped.

        `exit()` has always released. What it does not do is run on the
        crash path: textual's `_handle_exception` goes to `_fatal_error()`
        -> `_close_messages_no_wait()` and never calls `App.exit()`.
        Measured, against a real App subclass mirroring this exit funnel: a
        deliberate quit reached exit() and the unmount; an unhandled
        exception reached ONLY the unmount.

        So this drives `on_unmount` directly with a worker parked, which is
        the crash path's shape with textual's own teardown left out of it.
        """
        app = _bare_modal_app(lambda *a, **k: None)
        channel = _RecordingQueue()
        app._permission_channel = channel
        app._log_handler = None
        app._session_sink = object()

        app.on_unmount()

        assert channel.puts == [False], (
            "on_unmount released nothing, so the only release is on a "
            "funnel the crash path does not reach")
        assert app._shutting_down, (
            "the flag was not set either, so the seven ask_*_blocking "
            "guards stay open through teardown")

    @pytest.mark.asyncio
    async def test_unmount_is_dispatched_before_the_worker_is_waited_for(
            self):
        """The DEPENDENCY fact the fix rests on, pinned because nothing
        else in the tree would notice it changing.

        `App._shutdown` reads `await self._close_all()`, then
        `await self._close_messages()`, then `_dispatch_message(Unmount())`
        -- Unmount is THIRD. If either of the first two waited for the
        thread workers, a release at Unmount would be a release the worker
        could never see: it waits for the release, the shutdown waits for
        it, and the park's 600s timeout is what breaks the tie. Measured on
        the installed textual, the worker is released by the unmount and
        `App.run()` returns in 0.21s against a 3s park -- so Unmount is
        early enough.

        `TestShiftEnterIsStillNotTheKey` is the shape: pin the dependency
        fact a decision rests on, not the feature.
        """
        import queue as queue_module
        import threading

        from textual.app import App

        order = []

        class _Probe(App):
            def on_mount(self):
                self.run_worker(self._park, thread=True)

            def _park(self):
                order.append("parked")
                parked.set()
                try:
                    order.append("released %r" % (channel.get(timeout=5.0),))
                except queue_module.Empty:
                    order.append("TIMED OUT")
                finished.set()

            def on_unmount(self):
                order.append("unmount")
                channel.put(False)

        channel = queue_module.Queue()
        parked = threading.Event()
        finished = threading.Event()
        probe = _Probe()

        async with probe.run_test() as pilot:
            await pilot.pause()
            assert parked.wait(5.0), "the probe's worker never parked"
            probe.exit()

        # WAITED FOR, not assumed: leaving the context can return before
        # the released worker is scheduled again, and an `order` that is
        # merely incomplete would satisfy both assertions below for the
        # wrong reason.
        assert finished.wait(5.0), "the probe's worker never came back"
        assert "TIMED OUT" not in order, (
            "textual now waits for the thread workers before dispatching "
            "Unmount, so releasing there cannot work: " + repr(order))
        assert order.index("unmount") < order.index("released False"), order

    @pytest.mark.asyncio
    async def test_a_deliberate_quit_still_releases_exactly_once(
            self, _mocked_loop, monkeypatch):
        """Both funnels now release, and `exit()` keeps its own copy of the
        two lines -- removing it would leave the window between a quit and
        the unmount with no flag set, which is what the seven
        `ask_*_blocking` guards read.

        So the release runs twice on a deliberate quit, and this pins that
        the second one is free: `_release_permission_channel`
        reads-and-clears, so it finds nothing and puts nothing. A second
        `False` would be an answer to the NEXT ask if the field were reused.
        """
        _mocked_loop.patch("core.loop.registry.approval_needed",
                           return_value=True)
        _mocked_loop.patch("core.loop.registry.dispatch")
        monkeypatch.setattr("tui.app.queue.Queue", _RecordingQueue)

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app.query_one("#prompt").value = "do a thing"
            await pilot.press("enter")
            assert await settle(
                pilot, lambda: isinstance(app.screen, PermissionScreen))
            channel = app._permission_channel
            app.exit()
            await pilot.pause()

        assert channel.puts == [False], (
            "the release is not idempotent across the two funnels: %r"
            % (channel.puts,))


class TestTheModalRetestsTheShutdownFlagItself:
    """S14-03. The guard was in each of the seven callers and not in the
    one place they share, so it closed the sequential re-arm and left the
    concurrent one.
    """

    def test_a_shutting_down_app_declines_without_marshalling(self):
        """The ask must not push a modal onto an app that is going away,
        and must not park on a queue whose writer has already gone.

        `None` is the timeout path's own return value, which
        `interaction.decode` turns into the kind's declining default -- so
        this adds no new answer to the contract.
        """
        marshalled = []
        app = _bare_modal_app(lambda *a, **k: marshalled.append(a),
                              cls=_ChannelWatchingApp)
        app._shutting_down = True

        assert app._blocking_modal(object(), on_timeout=lambda s: None) is None
        assert marshalled == [], (
            "a modal was pushed onto an app that is shutting down")

    def test_the_queue_was_published_before_the_guard_declined(self):
        """The half a return value cannot show.

        A guard placed BEFORE the publication declines identically and
        leaves the race intact: the release reads a `None` field, puts
        nothing, and the ask publishes a moment later onto a queue with no
        writer left. Covering the publication is the whole point, so the
        test asserts the field was written before the decline.
        """
        app = _bare_modal_app(lambda *a, **k: None, cls=_ChannelWatchingApp)
        app._shutting_down = True

        app._blocking_modal(object(), on_timeout=lambda s: None)

        published = [w for w in app._channel_writes if w is not None]
        assert published, (
            "the guard declined BEFORE publishing the queue, so a release "
            "racing the publication still parks the worker")
        assert app._channel_writes[-1] is None, (
            "the finally did not clear the field")

    def test_an_app_that_is_not_shutting_down_still_asks(self):
        """The control. Without it the two tests above would pass against a
        `_blocking_modal` that declined unconditionally.
        """
        marshalled = []

        def working(push, screen, callback):
            marshalled.append(screen)
            callback(True)

        app = _bare_modal_app(working, cls=_ChannelWatchingApp)

        assert app._blocking_modal(object(), on_timeout=lambda s: None) is True
        assert len(marshalled) == 1


class TestTheModalLeavesNothingBehindWhenTheMarshalFails:
    """S14-04. Two pieces of state were installed before the `try` whose
    `finally` undoes them, with a call that raises in between.
    """

    def test_a_raising_marshal_clears_the_channel_and_resumes_the_clock(self):
        """`call_from_thread` raises `RuntimeError("App is not running")`
        when textual's `_loop` is None, which teardown sets.

        The clock is the half a user would read: `set_blocked(True)` stops
        the turn clock, and with the resume lost it stays stopped for the
        rest of the session -- so every later turn's time and `~tok/s` are
        wrong. TECHNICAL_DEBT 9's misreading, in the batch 61 machinery
        written to stop it.
        """
        def dead(push, screen, callback):
            raise RuntimeError("App is not running")

        app = _bare_modal_app(dead)

        with pytest.raises(RuntimeError, match="App is not running"):
            app._blocking_modal(object(), on_timeout=lambda s: None)

        assert app._permission_channel is None, (
            "the field stayed set, so it no longer means 'there is an ask "
            "outstanding' and a later release puts False on an orphan queue")
        assert app._meter._blocked_at is None, (
            "the turn clock is still paused, so every later turn's duration "
            "and ~tok/s are wrong")

    def test_the_exception_still_propagates(self):
        """Pinned because the fix must not become a swallow. The contract
        of this method is to return the dismissal value raw; a marshal that
        failed is not a dismissal, and the frame above is what reports it.
        """
        def dead(push, screen, callback):
            raise RuntimeError("App is not running")

        with pytest.raises(RuntimeError):
            _bare_modal_app(dead)._blocking_modal(
                object(), on_timeout=lambda s: None)

    def test_a_working_marshal_clears_both_as_it_always_did(self):
        """The control: the `finally` was already correct on the path that
        reaches it, and moving three statements inside the `try` must not
        change that.
        """
        def working(push, screen, callback):
            callback(True)

        app = _bare_modal_app(working)

        assert app._blocking_modal(object(), on_timeout=lambda s: None) is True
        assert app._permission_channel is None
        assert app._meter._blocked_at is None


class TestTheSessionWaitEndsOnAQuit:
    """S14-05. `_wait_for_sessions` had three exits and none of them was
    the shutdown flag, so the quit gesture answered insistence with a hang.
    """

    def _app(self, **attrs):
        app = VenastineApp.__new__(VenastineApp)
        app._cancel = None
        app.posted = []
        app.post_message = lambda message: app.posted.append(message)
        for name, value in attrs.items():
            setattr(app, name, value)
        return app

    def _drive(self, app, sessions, monkeypatch):
        """Run the real `_wait_for_sessions` on THIS thread.

        It returns or the stub raises `_StillSpinning`; there is no third
        outcome, which is what makes every assertion below exact.
        """
        from core import shell_sessions

        monkeypatch.setattr(shell_sessions, "sessions", sessions)
        app._wait_for_sessions("t1", object())

    def test_the_wait_ends_when_the_app_is_shutting_down(self, monkeypatch):
        """`closing` is set only by `SessionManager.close()`, reached from
        main.py's `finally` -- which runs after `run_tui()` returns, and
        `run_tui()` is `App.run()`, which does not return while this worker
        is alive. The only thing that would have stopped this loop ran
        after the thing it was waiting on.

        The flag goes up on the third wait, so the loop is already running
        when it changes: a flag set before the first iteration would pass
        against a loop that reads it once and never again.
        """
        app = self._app()
        sessions = _StubSessions(
            live=1,
            on_wait=lambda n: setattr(app, "_shutting_down", n >= 3))

        self._drive(app, sessions, monkeypatch)

        assert sessions.waits == 3, (
            "the loop did not stop on the first wait after the flag went up "
            "(%d waits)" % sessions.waits)

    def test_nothing_in_particular_does_not_end_the_wait(self, monkeypatch):
        """The control. Without it the test above would pass against a loop
        that returns immediately for any reason at all -- and the stub is
        what reports "still going", so this pins that the loop really does
        keep waiting while a session is live.
        """
        app = self._app()

        with pytest.raises(_StillSpinning):
            self._drive(app, _StubSessions(live=1), monkeypatch)

    def test_the_wait_still_ends_on_closing(self, monkeypatch):
        """The branch that already worked, pinned beside the new one so the
        two teardown signals stay one rule rather than one rule and a
        duplicate of it.
        """
        app = self._app()
        sessions = _StubSessions(live=1)
        sessions._on_wait = lambda n: setattr(sessions, "closing", n >= 3)

        self._drive(app, sessions, monkeypatch)

        assert sessions.waits == 3

    def test_a_quit_does_not_promise_a_next_message(self, monkeypatch):
        """The ORDER of the two tests, which is the user-visible half.

        A quit sets the shutdown flag AND the cancel token (S14-06), and
        the cancel branch posts "their results will arrive with your next
        message" -- true for escape, false for a quit, where there is no
        next message. Whichever test comes first decides what the user is
        told, so the order is the message.
        """
        from core.cancel import CancelToken

        app = self._app(_shutting_down=True)
        app._cancel = CancelToken()
        app._cancel.cancel("quitting")

        self._drive(app, _StubSessions(live=1), monkeypatch)

        assert app.posted == [], (
            "a quit was narrated as a stop that holds results for a next "
            "message: %r" % ([getattr(m, "text", m) for m in app.posted],))

    def test_escape_still_says_the_results_are_held(self, monkeypatch):
        """The control for the order: with the cancel token set and the app
        NOT shutting down, the note is still posted. CN2 is unchanged --
        escape stops the conversation and leaves the sessions running.
        """
        from core.cancel import CancelToken

        app = self._app()
        app._cancel = CancelToken()
        app._cancel.cancel("stopped from the keyboard")

        self._drive(app, _StubSessions(live=1), monkeypatch)

        assert len(app.posted) == 1, (
            "escape stopped narrating the held results")
        assert "next" in app.posted[0].text


class TestAQuitStopsTheTurnItSaysItStops:
    """S14-06. `_busy` covers a chat turn, a research run and `/compact`
    alike; only the research path read the flag, so on a chat turn the
    quitting line asserted an abandonment that did not happen.
    """

    @pytest.mark.asyncio
    async def test_quitting_cancels_the_running_turn(self, _mocked_loop):
        """The token, not a break in the drain, and the difference is
        measured: abandoning the generator on a `tool_call_start` event
        leaves D20's persisted `tool_use` with no `tool_result` -- M4's
        pairing broken and an unresumable thread. The token is tested
        between tool groups and `_finish_cancelled` writes a row for every
        call it will not run.
        """
        from core.cancel import CancelToken

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            app._busy = True
            app._cancel = CancelToken()
            assert not app._cancel.cancelled

            app.exit()
            await pilot.pause()

            assert app._cancel.cancelled, (
                "the quit announced that the work stops and left the turn "
                "draining against an app that has gone")
            assert app._cancel.reason == "quitting"

    @pytest.mark.asyncio
    async def test_the_flag_is_set_before_the_cancel(self, _mocked_loop):
        """The ordering `_wait_for_sessions` depends on: a worker that can
        see the cancellation can already see the flag, so it takes the
        teardown exit rather than the one that promises a next message.
        """
        from core.cancel import CancelToken

        seen = []

        app = VenastineApp("ANTHROPIC", "test-model", {})

        class _Watching(CancelToken):
            def cancel(self, reason="x"):
                seen.append(app._shutting_down)
                return super().cancel(reason)

        async with app.run_test() as pilot:
            await pilot.pause()
            app._busy = True
            app._cancel = _Watching()
            app.exit()
            await pilot.pause()

        assert seen == [True], (
            "the turn was cancelled before the shutdown flag was set, so a "
            "worker can see the stop without seeing the teardown")

    @pytest.mark.asyncio
    async def test_an_idle_quit_cancels_nothing(self, _mocked_loop):
        """The control. `_cancel` is None between turns (CN9 gives it the
        channel's lifetime), and a quit must not invent a token to cancel.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app._cancel is None
            app.exit()
            await pilot.pause()
        assert app._cancel is None

    @pytest.mark.asyncio
    async def test_the_line_claims_a_boundary_rather_than_an_abandonment(
            self, _mocked_loop):
        """The wording moved with the behaviour. It said the work "is
        abandoned at its next event", which was true of `_forwarding` and
        of nothing else -- `_consume` is recorded in BREAKING_CHANGES as
        deliberately untouched. What happens now is a cooperative stop: a
        tool call already running finishes (CN6), and every row the turn
        owes is written.
        """
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app._busy = True
            app.exit()
            await pilot.pause()
            said = app._transcript.as_text()

        assert "quitting" in said
        assert "stops at its next boundary" in said, said
        assert "abandoned" not in said, (
            "the line still claims an abandonment the chat path does not do")

class TestTheStrippedSequencesAreRecordedOnce:
    """Batch 145's third ruling, the app's half.

    The widget counts and this layer speaks, because `Transcript.write*`
    doing no logging is what stops `on_log_record_message` closing a loop.
    The widget's count is pinned in `test_live_output.py`; what is pinned
    here is that anything reads it -- which the mutation pass found nothing
    did.
    """

    @pytest.mark.asyncio
    async def test_a_turn_that_stripped_something_says_so_once(self, caplog):
        """INFO, so it reaches `logs/app.log` at the default level and goes
        through batch 144's redacting formatter -- and NOT the transcript,
        since `TranscriptLogHandler` is WARNING+ and a model that emitted a
        colour code is not a warning.
        """
        import logging

        from tui.app import TurnFinished

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            app._transcript.write_answer("a \x1b[2J b \x1b[31m c")
            with caplog.at_level(logging.INFO, logger="tui.app"):
                app.on_turn_finished(TurnFinished(None))

        records = [r for r in caplog.records
                   if "control sequence" in r.getMessage()]
        assert len(records) == 1, (
            "the turn stripped two sequences and the log says %r"
            % ([r.getMessage() for r in records],))
        assert records[0].levelno == logging.INFO
        assert "2" in records[0].getMessage(), records[0].getMessage()

    @pytest.mark.asyncio
    async def test_a_clean_turn_says_nothing(self, caplog):
        """The control. A line per turn whether or not anything was
        stripped is a line nobody can read anything from.
        """
        import logging

        from tui.app import TurnFinished

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            app._transcript.write_answer("nothing unusual here")
            with caplog.at_level(logging.INFO, logger="tui.app"):
                app.on_turn_finished(TurnFinished(None))

        assert not [r for r in caplog.records
                    if "control sequence" in r.getMessage()]

    @pytest.mark.asyncio
    async def test_the_count_does_not_carry_into_the_next_turn(self, caplog):
        """Read-and-clear, which is what makes it a count PER TURN rather
        than a total that only grows -- so a second turn with nothing in it
        reports nothing.
        """
        import logging

        from tui.app import TurnFinished

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            app._transcript.write_answer("a \x1b[2J b")
            app.on_turn_finished(TurnFinished(None))
            with caplog.at_level(logging.INFO, logger="tui.app"):
                app.on_turn_finished(TurnFinished(None))

        assert not [r for r in caplog.records
                    if "control sequence" in r.getMessage()]

    @pytest.mark.asyncio
    async def test_the_session_is_told_once_on_screen(self):
        """#239, the owner's choice: the first turn that strips anything
        puts ONE system line on screen, and a later one does not repeat it.
        A system line rather than a mark in the text, so the answer's own
        entry is exactly what it was."""
        from tui.app import TurnFinished

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            for text in ("a \x1b[2J b", "plain", "c \x1b[31m d"):
                app._transcript.write_answer(text)
                app.on_turn_finished(TurnFinished(None))
            entries = list(app._transcript._entries)

        said = [text for role, text in entries
                if role == "system" and "control sequences" in text]
        assert len(said) == 1, said
        assert "logs/app.log" in said[0]
        answers = [text for role, text in entries if role == "assistant"]
        assert answers[0] == "a  b", answers

    @pytest.mark.asyncio
    async def test_a_session_that_strips_nothing_is_told_nothing(self):
        """The control: a line on every session would say nothing."""
        from tui.app import TurnFinished

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            await pilot.pause()
            app._transcript.write_answer("nothing unusual here")
            app.on_turn_finished(TurnFinished(None))
            entries = list(app._transcript._entries)

        assert not [text for role, text in entries
                    if "control sequences" in text]


class TestThePermissionModalShowsWhatDrawsTextOutOfOrder:
    """TECHNICAL_DEBT 104, batch 160: the TUI half of the CLI's
    `TestAnApprovalShowsWhatDrawsTextOutOfOrder`. Since ROADMAP_v3 §145
    (TM4, batch 333) the SCREEN reveals, through its `Shown`, and the app
    hands it the text as it came, so the screen's count is the whole count;
    the first test reads what the screen draws."""

    def _screen(self, **kwargs):
        app = _timeout_app()
        app._shutting_down = False
        captured = {}

        def fake_blocking(screen, *, on_timeout):
            captured["screen"] = screen
            return False

        app._blocking_modal = fake_blocking          # instance shadow, not a patch
        app.ask_permission_blocking(
            kwargs.get("tool_name", "shell"),
            kwargs.get("params", {"command": "ls"}),
            kwargs.get("notice"), kwargs.get("rationale"),
            kwargs.get("headline"), kwargs.get("asked_by"), 0)
        return captured["screen"]

    @pytest.mark.asyncio
    async def test_the_headline_and_every_text_field_are_revealed(self):
        from textual.app import App

        screen = self._screen(headline="ls notes\u202etxt.exe",
                              rationale="safe\u2066",
                              notice="host\u200b",
                              asked_by="scout\ufeff")
        assert screen._headline == "ls notes\u202etxt.exe"
        host = App()
        async with host.run_test(size=(120, 50)) as pilot:
            await host.push_screen(screen)
            await pilot.pause()
            drawn = {name: str(screen.query_one(f"#permission-{name}").visual)
                     for name in ("command", "params", "asker")}
        assert "ls notes<U+202E>txt.exe" in drawn["command"]
        assert "safe<U+2066>" in drawn["params"]
        assert "host<U+200B>" in drawn["params"]
        assert "scout<U+FEFF>" in drawn["asker"]
        assert "\u202e" not in drawn["command"]

    def test_ordinary_text_reaches_the_screen_unchanged(self):
        """The control, including the None a tool with no headline sends."""
        screen = self._screen(headline="ls -la", rationale=None)
        assert screen._headline == "ls -la"
        assert screen._rationale is None
