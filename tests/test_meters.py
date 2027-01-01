"""
test_meters.py

Batch 61's `tui/meters.py`, driven directly.

NO PILOT AND NO CLOCK, which is the whole reason `TurnMeter` takes `now`
as a parameter instead of reading one. A live timer tested through a real
0.4s tick is a test that either sleeps or flakes; every case here hands the
meter the seconds it wants and asserts on arithmetic. The painted result --
that these strings reach the prompt's border, and that they move while the
commit cap is withholding a table -- is `test_tui.py`'s job, because that
is a wiring question and this is not.
"""

import pytest

from tui import meters
from tui.meters import TurnMeter

# ---------------------------------------------------------------------------
# ---- Formatting -----------------------------------------------------------
# ---------------------------------------------------------------------------

class TestTheFiguresAreReadableAtEveryScale:
    """Two formatters, and each is coarser than the last on purpose."""

    @pytest.mark.parametrize("seconds,expected", [
        (0.0, "0.0s"),
        (0.04, "0.0s"),
        (12.44, "12.4s"),
        (59.9, "59.9s"),
        (59.95, "1m00s"),
        (59.96, "1m00s"),
        (59.99, "1m00s"),
        (60.0, "1m00s"),
        (61.5, "1m01s"),
        (3599.0, "59m59s"),
        (3600.0, "1h00m"),
        (7380.0, "2h03m"),
        (86340.0, "23h59m"),
        (86400.0, "1d00h"),
        (223200.0, "2d14h"),
    ])
    def test_a_turn_reads_in_tenths_under_a_minute_and_whole_seconds_above(
            self, seconds, expected):
        assert meters._duration(seconds) == expected

    @pytest.mark.parametrize("seconds,expected", [
        (0.0, "up 0s"),
        (59.9, "up 59s"),
        (60.0, "up 1m"),
        (119.0, "up 1m"),
        (3599.0, "up 59m"),
        (3600.0, "up 1h00m"),
        (7380.0, "up 2h03m"),
        (86340.0, "up 23h59m"),
        (86400.0, "up 1d00h"),
        (223200.0, "up 2d14h"),
    ])
    def test_uptime_is_coarser_than_the_turn_clock(self, seconds, expected):
        """Deliberately no tenths.

        A figure carrying tenths changes on every tick, so the change-guard
        in app.py would repaint the border twice a second forever to report
        something nobody is watching. Minutes change a minute apart.
        """
        assert meters._uptime(seconds) == expected


# ---------------------------------------------------------------------------
# ---- The turn clock -------------------------------------------------------
# ---------------------------------------------------------------------------

class TestTheClockMeasuresTheHarnessAndNotTheHuman:

    def test_elapsed_is_wall_clock_when_nothing_blocks(self):
        m = TurnMeter()
        m.begin_session(100.0)
        m.start(100.0)
        assert m.elapsed(112.5) == pytest.approx(12.5)

    def test_a_modal_does_not_count_toward_the_turn(self):
        """The decision this feature was asked to make: a 30-second
        permission answer is the user's time, and counting it makes the
        model look slow and the throughput figure collapse."""
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.set_blocked(True, 2.0)
        m.set_blocked(False, 32.0)          # thirty seconds reading a modal
        assert m.elapsed(40.0) == pytest.approx(10.0)

    def test_time_inside_an_open_modal_is_excluded_before_it_closes(self):
        """The pause has to apply WHILE the modal is up, not only once it
        dismisses -- otherwise the figure climbs for thirty seconds and
        then jumps backwards, which reads as a bug."""
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.set_blocked(True, 5.0)
        assert m.elapsed(25.0) == pytest.approx(5.0)

    def test_blocking_is_idempotent_in_both_directions(self):
        """Two routes drive this -- the tick's screen-stack read and the
        permission path's direct call -- and they are allowed to overlap.
        Idempotence is what makes them ONE piece of state rather than two
        that have to agree."""
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.set_blocked(True, 2.0)
        m.set_blocked(True, 3.0)            # the second observer
        m.set_blocked(False, 12.0)
        m.set_blocked(False, 13.0)          # and its release
        assert m.elapsed(20.0) == pytest.approx(10.0)

    def test_a_second_start_does_not_restart_a_running_turn(self):
        """`_busy = True` is assigned more than once on at least one path.
        Resetting the clock there would silently under-report every turn
        that took it."""
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.start(5.0)
        assert m.elapsed(10.0) == pytest.approx(10.0)

    def test_stop_returns_the_active_seconds_and_ends_the_turn(self):
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.set_blocked(True, 1.0)
        m.set_blocked(False, 6.0)
        assert m.stop(11.0) == pytest.approx(6.0)
        assert m.running is False
        assert m.elapsed(99.0) == 0.0

    def test_stop_returns_none_when_no_turn_was_running(self):
        """NONE, not 0.0. `_busy` is cleared on paths where it was never
        set, and the caller has to tell "nothing ran" from "it was
        instant" -- one of those gets a transcript line and the other must
        not."""
        assert TurnMeter().stop(10.0) is None

    def test_a_backwards_clock_reports_zero_rather_than_raising(self):
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(10.0)
        assert m.elapsed(4.0) == 0.0

    def test_beginning_the_session_twice_keeps_the_first_answer(self):
        m = TurnMeter()
        m.begin_session(100.0)
        m.begin_session(500.0)
        assert m.subtitle(160.0) == "up 1m"


# ---------------------------------------------------------------------------
# ---- The live estimate ----------------------------------------------------
# ---------------------------------------------------------------------------

class TestTheLiveRateIsAnEstimateAndSaysSo:

    def test_the_rate_divides_characters_by_the_active_seconds(self):
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.add_output_chars(400)             # 100 tokens at CHARS_PER_TOKEN
        assert m.rate(10.0) == pytest.approx(10.0)

    def test_the_rate_ignores_time_spent_waiting_on_a_human(self):
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.add_output_chars(400)
        m.set_blocked(True, 10.0)
        m.set_blocked(False, 40.0)
        # Ten active seconds, not forty.
        assert m.rate(40.0) == pytest.approx(10.0)

    def test_no_rate_before_the_floor_because_it_would_be_noise(self):
        """The first delta of a turn divided by a hundredth of a second
        renders thousands of tokens a second and then collapses, which
        reads as a bug rather than as a measurement settling."""
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.add_output_chars(40)
        assert m.rate(0.01) is None
        assert m.rate(meters.RATE_FLOOR_S) is not None

    def test_no_rate_before_any_output_has_arrived(self):
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        assert m.rate(5.0) is None

    def test_characters_arriving_outside_a_turn_are_not_counted(self):
        m = TurnMeter()
        m.begin_session(0.0)
        m.add_output_chars(4000)
        m.start(0.0)
        assert m.rate(10.0) is None

    def test_each_turn_starts_its_own_count(self):
        """A rate carrying the previous turn's characters would make the
        second turn of a session look twice as fast as it was."""
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.add_output_chars(4000)
        m.stop(10.0)
        m.start(10.0)
        m.add_output_chars(400)
        assert m.rate(20.0) == pytest.approx(10.0)


# ---------------------------------------------------------------------------
# ---- What lands on the border ---------------------------------------------
# ---------------------------------------------------------------------------

class TestTheSubtitleSaysOnlyWhatItKnows:

    def test_nothing_at_all_before_the_session_is_on_screen(self):
        """None rather than "", so a bare-built app renders the border it
        always rendered."""
        assert TurnMeter().subtitle(10.0) is None

    def test_an_idle_session_shows_uptime_alone(self):
        m = TurnMeter()
        m.begin_session(0.0)
        assert m.subtitle(300.0) == "up 5m"

    def test_a_running_turn_shows_all_three(self):
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(288.0)
        m.add_output_chars(4 * 34 * 12)
        assert m.subtitle(300.0) == "12.0s  ~34 tok/s  up 5m"

    def test_the_rate_is_absent_until_it_means_something(self):
        """Elapsed and uptime still show. A turn that has produced nothing
        yet is exactly when a reader most wants to see the seconds
        moving."""
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(295.0)
        assert m.subtitle(300.0) == "5.0s  up 5m"

    def test_the_estimate_is_marked_as_one(self):
        """The tilde is CHARS_PER_TOKEN, admitted. The completion line
        carries no tilde because it divides the provider's own count."""
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.add_output_chars(400)
        assert "~" in m.subtitle(10.0)


# ---------------------------------------------------------------------------
# ---- The line under the answer --------------------------------------------
# ---------------------------------------------------------------------------

class TestTheCompletionLineNeverInventsACount:

    def test_the_time_alone_when_the_provider_reports_no_usage(self):
        """Twelve of the fifteen configured providers report no usage on
        a streaming call (D21). A zero there would say the model wrote
        nothing, which is a claim, not an absence."""
        assert TurnMeter().completion(12.4, None) == "took 12.4s"

    def test_a_zero_count_is_treated_as_no_count(self):
        assert TurnMeter().completion(12.4, 0) == "took 12.4s"

    def test_the_exact_count_and_rate_when_the_provider_reports_them(self):
        assert TurnMeter().completion(12.0, 418) == \
            "took 12.0s · 418 tokens out · 35 tok/s"

    def test_the_count_is_grouped_for_reading(self):
        assert "12,345 tokens out" in TurnMeter().completion(60.0, 12345)

    def test_no_rate_below_the_floor_but_the_count_survives(self):
        """An instant turn still has a real token count; only the division
        is refused."""
        line = TurnMeter().completion(0.1, 40)
        assert line == "took 0.1s · 40 tokens out"

    def test_the_completion_rate_carries_no_tilde(self):
        """It is a different instrument from the live figure: the
        provider's own count over the measured time, not characters over a
        constant."""
        assert "~" not in TurnMeter().completion(12.0, 418)

# ---------------------------------------------------------------------------
# ---- TECHNICAL_DEBT 38 (batch 118): the rate's denominator ----------------
# ---------------------------------------------------------------------------

class TestAToolRunningIsNotTheModelWriting:
    """`~0 tok/s` needs only fewer than two characters per active second,
    and before batch 118 the whole turn was active: a tool taking two
    minutes counted in full while generating nothing.

    `elapsed` still counts it, deliberately -- the transcript line says
    `took`, and a two-minute tool is part of how long the turn took. Only
    the rate subtracts it.
    """

    def test_the_rate_excludes_a_running_tool(self):
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.add_output_chars(400)             # 100 tokens
        m.set_tool_running(1, 10.0)
        m.set_tool_running(-1, 70.0)        # a sixty-second tool
        # Ten generating seconds, not seventy.
        assert m.rate(70.0) == pytest.approx(10.0)

    def test_elapsed_still_counts_it(self):
        """The two clocks answer different questions, and this is the one
        that must NOT change: a user who waited seventy seconds is told
        seventy seconds."""
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.set_tool_running(1, 10.0)
        m.set_tool_running(-1, 70.0)
        assert m.elapsed(70.0) == pytest.approx(70.0)
        assert m.generating(70.0) == pytest.approx(10.0)

    def test_a_tool_still_running_is_excluded_as_it_runs(self):
        """The figure is read on a tick, so the open window has to count
        before its result arrives -- otherwise the rate collapses live and
        then recovers, which reads as a bug."""
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.add_output_chars(400)
        m.set_tool_running(1, 10.0)
        assert m.rate(70.0) == pytest.approx(10.0)

    def test_the_zero_case_itself(self):
        """The reported symptom, as arithmetic. A hundred characters over
        sixty seconds of which fifty were a tool: `~0 tok/s` before, and a
        number that means something now."""
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.add_output_chars(100)             # 25 tokens
        m.set_tool_running(1, 5.0)
        m.set_tool_running(-1, 55.0)        # fifty seconds of tool
        assert round(m.elapsed(60.0)) == 60
        assert round(25 / m.elapsed(60.0)) == 0        # what it showed
        assert round(m.rate(60.0)) == 2                # what it shows now

    def test_parallel_tools_are_depth_counted(self):
        """`_dispatch_parallel` runs a response's tool calls together, so a
        boolean would un-pause on the FIRST result while two were still
        running -- and the rate would count their remaining time as
        generation."""
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.add_output_chars(400)
        m.set_tool_running(1, 10.0)
        m.set_tool_running(1, 11.0)
        m.set_tool_running(1, 12.0)
        m.set_tool_running(-1, 30.0)        # one finishes
        m.set_tool_running(-1, 40.0)        # another
        assert m.generating(50.0) == pytest.approx(10.0)
        m.set_tool_running(-1, 70.0)        # the last one
        assert m.generating(70.0) == pytest.approx(10.0)

    def test_an_unbalanced_result_cannot_drive_the_depth_negative(self):
        """A `tool_result` with no start -- a replayed event, a turn that
        began mid-call -- must not leave the depth at -1, where the next
        start would fail to pause anything."""
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.add_output_chars(400)
        m.set_tool_running(-1, 5.0)
        m.set_tool_running(1, 10.0)
        m.set_tool_running(-1, 70.0)
        assert m.generating(70.0) == pytest.approx(10.0)

    def test_an_approval_inside_a_tool_window_is_subtracted_once(self):
        """THE OVERLAP CASE. Approval is asked for from inside a tool call,
        so a human wait sits inside a tool window. `elapsed` already
        removes the human wait; subtracting the tool window across it as
        well would take the same seconds twice and could drive the
        denominator negative.
        """
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.add_output_chars(400)
        m.set_tool_running(1, 10.0)
        m.set_blocked(True, 20.0)           # the modal goes up
        m.set_blocked(False, 320.0)         # five minutes of human
        m.set_tool_running(-1, 330.0)       # the tool finishes
        # Wall 330, minus 300 human = 30 elapsed. Of that, the tool held
        # 10->20 and 320->330, so 20 seconds. Ten left to generate in.
        assert m.elapsed(330.0) == pytest.approx(30.0)
        assert m.generating(330.0) == pytest.approx(10.0)
        assert m.rate(330.0) == pytest.approx(10.0)

    def test_the_denominator_never_goes_negative(self):
        """The clamp earns its place: if the two pauses ever stopped being
        disjoint this is what would show, and a negative denominator turns
        a rate into a nonsense figure rather than a missing one."""
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.add_output_chars(400)
        m.set_tool_running(1, 0.0)
        m.set_blocked(True, 0.0)
        m.set_blocked(False, 100.0)
        assert m.generating(100.0) >= 0.0
        assert m.rate(100.0) is None        # below the floor, not negative

    def test_a_new_turn_forgets_the_previous_tool_time(self):
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.set_tool_running(1, 1.0)
        m.set_tool_running(-1, 50.0)
        m.stop(60.0)

        m.start(100.0)
        m.add_output_chars(400)
        assert m.generating(110.0) == pytest.approx(10.0)
        assert m.rate(110.0) == pytest.approx(10.0)

    def test_tool_state_outside_a_turn_is_ignored(self):
        """`set_tool_running` is driven from an event handler, which can
        see a result for a turn this meter never started."""
        m = TurnMeter()
        m.begin_session(0.0)
        m.set_tool_running(1, 1.0)
        m.start(10.0)
        m.add_output_chars(400)
        assert m.generating(20.0) == pytest.approx(10.0)


# ---------------------------------------------------------------------------
# ---- ROADMAP_v3 §97: the completion rate's clock, and k/M/B ---------------
# ---------------------------------------------------------------------------

class TestTheCompletionRateDividesByGeneratingTime:
    """§97 UF1, the owner's choice: the line under the answer divides the
    provider's count by the seconds the model was writing, and `took`
    stays the turn's elapsed time. Until batch 264 it divided by `took`,
    so a turn that ran a two-minute tool or waited on a background session
    read a few tokens a second."""

    def test_the_rate_uses_generating_and_took_uses_elapsed(self):
        line = TurnMeter().completion(100.0, 600, generating=4.0)
        assert line == "took 1m40s · 600 tokens out · 150 tok/s"

    def test_a_caller_with_no_generating_time_keeps_the_old_division(self):
        assert (TurnMeter().completion(10.0, 100)
                == "took 10.0s · 100 tokens out · 10 tok/s")

    def test_generating_below_the_floor_shows_no_rate(self):
        """The floor reads the time the rate divides by, not `took`: a
        rate over a third of a second is noise however long the turn."""
        line = TurnMeter().completion(100.0, 600, generating=0.3)
        assert line == "took 1m40s · 600 tokens out"

    def test_a_zero_generating_time_is_not_a_division_by_zero(self):
        assert (TurnMeter().completion(5.0, 50, generating=0.0)
                == "took 5.0s · 50 tokens out")


class TestTheSessionWaitIsNotTheModelWriting:
    """§97 UF1. A turn that starts background sessions is held open until
    they are done (SS2), and the seconds between its wake turns were
    counted as generating time."""

    def test_the_wait_leaves_generating_and_stays_in_elapsed(self):
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.set_waiting(True, 10.0)
        m.set_waiting(False, 70.0)          # a wake turn begins
        assert m.elapsed(80.0) == pytest.approx(80.0)
        assert m.generating(80.0) == pytest.approx(20.0)

    def test_a_wait_still_open_is_excluded_as_it_runs(self):
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.set_waiting(True, 5.0)
        assert m.generating(65.0) == pytest.approx(5.0)

    def test_a_second_true_does_not_restart_the_window(self):
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.set_waiting(True, 5.0)
        m.set_waiting(True, 50.0)
        m.set_waiting(False, 60.0)
        assert m.generating(60.0) == pytest.approx(5.0)

    def test_a_tool_inside_the_wait_is_not_subtracted_twice(self):
        """One window for both: a tool finishing during a wait must not
        close the pause the wait still holds, and the overlap counts once."""
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.set_waiting(True, 10.0)
        m.set_tool_running(1, 20.0)
        m.set_tool_running(-1, 30.0)        # the wait is still on
        m.set_waiting(False, 40.0)
        assert m.generating(50.0) == pytest.approx(20.0)

    def test_a_modal_during_the_wait_is_subtracted_once(self):
        """`set_blocked`'s disjointness, for the new pause: the human wait
        already leaves `elapsed`, so the session wait across it must not
        take the same seconds again."""
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.set_waiting(True, 10.0)
        m.set_blocked(True, 20.0)
        m.set_blocked(False, 120.0)         # a hundred seconds of human
        m.set_waiting(False, 130.0)
        # Wall 140, minus 100 human = 40 elapsed; the wait held 10->20
        # and 120->130, so 20 seconds, which leaves 20 to generate in.
        assert m.elapsed(140.0) == pytest.approx(40.0)
        assert m.generating(140.0) == pytest.approx(20.0)

    def test_waiting_outside_a_turn_is_ignored(self):
        m = TurnMeter()
        m.begin_session(0.0)
        m.set_waiting(True, 1.0)
        m.start(10.0)
        assert m.generating(20.0) == pytest.approx(10.0)

    def test_a_new_turn_is_not_waiting(self):
        """A turn stopped mid-wait -- a quit, an escape -- must not leave
        the next turn's clock paused from its first second."""
        m = TurnMeter()
        m.begin_session(0.0)
        m.start(0.0)
        m.set_waiting(True, 5.0)
        m.stop(10.0)
        m.start(20.0)
        # A tool makes the new turn re-read its pause: a wait flag left
        # over would hold the pause open after the tool had finished.
        m.set_tool_running(1, 22.0)
        m.set_tool_running(-1, 24.0)
        assert m.generating(30.0) == pytest.approx(8.0)


class TestTokenCountsReadInKMAndB:
    """§97 UF3, the owner's choice: one formatter for the usage line, so a
    thread past a million billed stops reading `billed 12345k`."""

    @pytest.mark.parametrize("n,expected", [
        (0, "0"),
        (950, "950"),
        (1_000, "1k"),
        (41_234, "41k"),
        (118_000, "118k"),
        (999_499, "999k"),
        (999_600, "1.0M"),      # rounds up into the next unit
        (1_200_000, "1.2M"),
        (9_940_000, "9.9M"),
        (9_960_000, "10M"),     # one decimal only below ten of a unit
        (12_000_000, "12M"),
        (999_700_000, "1.0B"),
        (1_500_000_000, "1.5B"),
        (12_000_000_000, "12B"),
    ])
    def test_each_scale(self, n, expected):
        assert meters.short_count(n) == expected

    def test_b_is_the_last_unit(self):
        assert meters.short_count(4_000_000_000_000) == "4000B"
