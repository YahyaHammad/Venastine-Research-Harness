"""
test_live_output.py

ROADMAP_v2 §38: the transcript renders an answer as it arrives, and a
turn's reasoning is visible.

Two halves, tested at two levels for a reason.

The COMMIT machinery is tested on a bare-built `Transcript` with its
`write` replaced by a recorder. That is the honest instrument: RichLog
stores rendered segments, so "is it on screen yet" cannot be read back
from the widget -- but every path into it goes through `write`, so
counting those calls measures exactly the thing §38 changed. A bare widget
also has no size, which exercises the newline rule; the width rule gets
`_wrap_width` stubbed, which is the seam the real measurement goes
through.

The WIRING is tested through the pilot, because a handler called by hand
proves the function works and not that the app routes to it -- test_tui.py's
rule, and the same reason AC2 asserts on the dispatched tool.

What is deliberately NOT here: anything asserting that thinking reaches the
persisted thread or the wire. It must not (O1), and
tests/test_client_streaming.py pins that where it is decided.
"""

import pytest

from core.events import LoopEvent
from tests.conftest import pump, settle
from tui.widgets import (
    THINKING_BAR,
    THINKING_CLOSE,
    THINKING_OPEN,
    ThinkingIndicator,
    Transcript,
)

#: The label §43 moved. Written with a leading newline, so rows are
#: matched on the text rather than compared whole.
LABEL = "venastine ›"


def _recording_transcript():
    """A Transcript whose renders are captured as plain strings.

    `write` is the single sink for every path -- _render_entry,
    _render_blocks, the thinking rows -- so recording it sees everything
    that reached the screen, in order, without a running app.
    """
    transcript = Transcript()
    written = []
    transcript.write = lambda content, *a, **kw: written.append(str(content))
    return transcript, written


def _recording_objects():
    """The same harness keeping the Rich objects instead of their text,
    for the one assertion a string cannot carry: which STYLE a row went
    out with."""
    transcript = Transcript()
    written = []
    transcript.write = lambda content, *a, **kw: written.append(content)
    return transcript, written


# ===========================================================================
# ---- The commit rules (O7) ------------------------------------------------
# ===========================================================================

class TestTextIsCommittedBeforeTheTurnEnds:
    """The defect §38 exists for: `stream_delta` buffered and nothing but
    `flush_stream` ever drew. A plain answer with no tool calls therefore
    showed nothing until TurnFinished."""

    def test_a_completed_line_reaches_the_screen_without_a_flush(self):
        transcript, written = _recording_transcript()

        transcript.stream_delta("The harness reads providers.json\n")

        assert written, (
            "nothing was drawn for a completed line -- this is the whole "
            "regression: stream_delta buffering with no commit path means a "
            "plain answer appears only at the end of the turn")
        assert any("providers.json" in row for row in written)

    def test_an_incomplete_line_is_still_held(self):
        """The other half. Committing a partial row would be worse than
        buffering: RichLog cannot rewrite it, so the rest of the sentence
        would land on the next row."""
        transcript, written = _recording_transcript()

        transcript.stream_delta("The harness reads")

        assert written == []

    def test_the_held_tail_arrives_on_flush(self):
        transcript, written = _recording_transcript()
        transcript.stream_delta("one\n")
        transcript.stream_delta("two")

        assert transcript.flush_stream() == "one\ntwo"
        assert any("two" in row for row in written)

    def test_a_long_paragraph_streams_at_row_boundaries(self):
        """Without the width rule a single unbroken paragraph -- the shape
        a model actually produces -- would hold to the end of the turn on
        the newline rule alone, which is the defect surviving in the
        commonest case."""
        transcript, written = _recording_transcript()
        transcript._wrap_width = lambda prefix="": 20
        source = "word " * 12

        transcript.stream_delta(source)                # no newline at all

        body = [row for row in written if "venastine" not in row]
        assert body, "a paragraph longer than several rows drew nothing"
        # Each committed row is a whole one: broken at a space, so the rows
        # concatenate back into a prefix of what the model wrote and no
        # word is cut across two of them.
        assert all(row.endswith(" ") for row in body), body
        assert source.startswith("".join(body))

    def test_an_over_long_token_is_cut_rather_than_held_forever(self):
        """A URL with no spaces in it. Rich's own wrapping breaks a word
        too long for the line; holding until a newline would stall the
        stream on exactly the content research mode produces."""
        transcript, written = _recording_transcript()
        transcript._wrap_width = lambda prefix="": 20

        transcript.stream_delta("h" * 45)

        assert written


class TestTheEntryLogSurvivesChunking:
    """O7's load-bearing half. The rows go out in pieces; `_entries` must
    still hold ONE entry per answer, or /copy hands back an answer split
    across as_text()'s blank-line joins and /theme replays a
    "venastine ›" label per fragment."""

    def test_a_multi_chunk_answer_is_one_entry(self):
        transcript, _ = _recording_transcript()

        for delta in ("alpha\n", "beta\n", "gamma"):
            transcript.stream_delta(delta)
        transcript.flush_stream()

        assistant = [e for e in transcript._entries if e[0] == "assistant"]
        assert len(assistant) == 1
        assert assistant[0][1] == "alpha\nbeta\ngamma"

    def test_as_text_matches_the_unchunked_answer(self):
        streamed, _ = _recording_transcript()
        for delta in ("alpha\n", "beta\n", "gamma"):
            streamed.stream_delta(delta)
        streamed.flush_stream()

        whole, _ = _recording_transcript()
        whole.write_answer("alpha\nbeta\ngamma")

        assert streamed.as_text() == whole.as_text()

    def test_an_abandoned_turn_keeps_what_it_committed(self):
        """A turn that dies mid-answer (an error, a quit) leaves the entry
        open. What reached the screen has to be in the log, or /copy all
        after a failed turn returns less than the user can see."""
        transcript, _ = _recording_transcript()
        transcript.stream_delta("half an answer\n")

        assert transcript._entries[-1] == ("assistant", "half an answer\n")

    def test_rerender_replays_a_streamed_answer_as_one_block(self):
        transcript, written = _recording_transcript()
        for delta in ("alpha\n", "beta"):
            transcript.stream_delta(delta)
        transcript.flush_stream()

        transcript.clear = lambda: None
        written.clear()
        transcript.rerender()

        labels = [row for row in written if "venastine" in row]
        assert len(labels) == 1, (
            f"one label per answer, got {len(labels)} -- _entries grew a "
            f"row per committed chunk")


class TestAnOpenFenceIsHeld:
    """O7. A fence cannot be highlighted until it closes and RichLog cannot
    restyle a row it drew, so committing the opener plain would lose §26's
    highlighting for the block AND leave _split_fences counting from the
    wrong place for the rest of the answer."""

    def test_nothing_commits_while_a_fence_is_open(self):
        transcript, written = _recording_transcript()

        transcript.stream_delta("Here:\n")
        written.clear()
        transcript.stream_delta("```python\nx = 1\n")

        assert written == []

    def test_the_closed_block_renders_highlighted(self):
        transcript, written = _recording_transcript()
        transcript.stream_delta("```python\nx = 1\n```\n")

        assert any("Syntax" in row or "x = 1" in row for row in written), \
            "the closed fence never reached the screen"

    def test_a_prefix_that_would_reopen_the_fence_is_held(self):
        """The subtle one. `_fence_is_open` is checked against
        `_stream_text + chunk`, not the whole buffer: a block whose closing
        fence has no newline after it yet puts the LAST NEWLINE INSIDE the
        fence, so the otherwise-committable prefix ends mid-block."""
        transcript, written = _recording_transcript()

        transcript.stream_delta("```py\ncode\n```")   # no trailing newline

        assert written == [], (
            "committed a prefix ending inside the fence -- the whole buffer "
            "has an even backtick count, which is why checking it instead of "
            "the prefix looks right and is not")


class TestATableIsHeldAndDrawnWhole:
    """Batch 53. §38's fence hold, generalised: RichLog appends and cannot
    rewrite a drawn row, so a table committed row by row would render as
    its own pipes and could never be put right.

    The grammar itself is tested in tests/test_markdown_render.py. What is
    here is what the WIDGET does with it -- which rows reach the screen and
    when, and that the entry log still holds the markdown the model wrote.
    """

    TABLE = ("| Domain | Skills |\n"
             "|---|---|\n"
             "| math | proof-writing |\n")

    def test_nothing_commits_while_a_table_is_open(self):
        transcript, written = _recording_transcript()

        transcript.stream_delta("Here:\n")
        written.clear()
        transcript.stream_delta(self.TABLE)

        assert written == [], (
            "a table row reached the screen before the table ended -- "
            "RichLog cannot rewrite it, so the grid can never be drawn")

    def test_the_prose_before_it_streams_anyway(self):
        """What the CAP buys over §38's rejection. The paragraph above a
        table has finished arriving and has nothing to do with it."""
        transcript, written = _recording_transcript()

        transcript.stream_delta("Here:\n" + self.TABLE)

        assert any("Here:" in row for row in written)
        assert not any("Domain" in row for row in written)

    def test_a_non_table_line_releases_it_as_a_grid(self):
        from rich.table import Table

        transcript, written = _recording_objects()
        transcript.stream_delta(self.TABLE + "\nAfter.\n")

        tables = [row for row in written if isinstance(row, Table)]
        assert len(tables) == 1, "the table did not render as a rich Table"
        assert tables[0].row_count == 1

    def test_a_table_open_at_the_flush_still_draws(self):
        """A table has no terminator, so a turn that ends on one is the
        normal way of finishing the last table in an answer -- not an
        edge case."""
        from rich.table import Table

        transcript, written = _recording_objects()
        transcript.stream_delta(self.TABLE)
        transcript.flush_stream()

        assert any(isinstance(row, Table) for row in written)

    def test_the_entry_keeps_the_markdown_not_the_grid(self):
        """The rule the thinking bar and the diff block already follow:
        `_entries` holds what the model wrote, so /copy hands back pipes a
        reader can paste somewhere else and a /theme replay re-derives the
        box rather than replaying one drawn once."""
        transcript, _ = _recording_transcript()
        transcript.stream_delta(self.TABLE + "\nAfter.\n")
        transcript.flush_stream()

        assistant = [text for role, text in transcript._entries
                     if role == "assistant"]
        assert len(assistant) == 1
        assert assistant[0] == self.TABLE + "\nAfter.\n"
        assert "| Domain | Skills |" in transcript.as_text()

    @pytest.mark.asyncio
    async def test_a_table_is_spaced_like_a_fence(self):
        """One rule for the two renderable blocks, asserted on drawn rows.

        `text.split("```")` puts the newline after a closing fence into the
        FOLLOWING plain run, so the trimming in `_render_blocks` finds two
        there and keeps one -- a fence draws a blank line after it. A table
        that consumed its own last newline left one behind, the trimming
        took it, and the paragraph after a table butted straight up against
        the bottom border while the same paragraph after a fence did not.

        Rendered rather than parsed, because the parse was where the
        asymmetry hid: both block lists looked reasonable on their own.
        """
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(60, 30)) as pilot:
            transcript = app._transcript

            def rows(text):
                transcript.clear()
                transcript._entries.clear()
                transcript.write_answer(text)
                return [strip.text.rstrip() for strip in transcript.lines]

            fence = rows("before:\n\n```py\nx = 1\n```\n\nafter.\n")
            table = rows("before:\n\n| a | b |\n|---|---|\n| 1 | 2 |\n"
                         "\nafter.\n")
            await pilot.pause()

        assert fence[-2] == "" and fence[-1] == "after."
        assert table[-2] == "" and table[-1] == "after.", (
            "a table and a fence space their following paragraph "
            f"differently: {table[-3:]!r} against {fence[-3:]!r}")

    def test_a_cell_that_looks_like_console_markup_survives_verbatim(self):
        """Cells are `Text`, and both halves of why were measured against
        the pinned Rich rather than assumed.

        A bare `str` cell is parsed for console markup by the console that
        renders it, and the RichLog's own `markup=False` does not reach
        inside a renderable. `[bold]x` then renders as `x` -- swallowed,
        with nothing raised -- and `a[/]b` raises `MarkupError`, which is
        batch 42's RA1 arriving in the middle of an answer instead of in a
        modal. `[1, 2]` survives either way, which is why the rule is
        about the TYPE and not about scanning for brackets.

        Rendered for real through a Console: asserting that a Table object
        was built proves nothing about what markup does to it, since the
        parsing happens at render time.
        """
        import io

        from rich.console import Console
        from rich.table import Table

        transcript, written = _recording_objects()
        transcript.stream_delta(
            "| Selector | Note |\n"
            "|---|---|\n"
            "| [bold]x | swallowed if this cell were a str |\n"
            "| a[/]b | MarkupError if this cell were a str |\n"
            "\ndone\n")

        table = next(row for row in written if isinstance(row, Table))
        buffer = io.StringIO()
        Console(file=buffer, width=120).print(table)
        drawn = buffer.getvalue()

        assert "[bold]x" in drawn, \
            "the markup tag was swallowed -- this cell reached Rich as a str"
        assert "a[/]b" in drawn


class TestTheSplitRuleItself:

    @pytest.mark.parametrize("pending,width,expected", [
        ("a\nb", 0, ("a\n", "b")),            # newline rule, width unknown
        ("no newline", 0, ("", "no newline")),  # nothing committable
        ("a\nb\nc", 0, ("a\nb\n", "c")),      # up to the LAST newline
        ("", 0, ("", "")),
    ])
    def test_the_newline_rule(self, pending, width, expected):
        assert Transcript._split_committable(pending, width) == expected

    def test_a_short_tail_is_not_cut_by_the_width_rule(self):
        assert Transcript._split_committable("short", 20) == ("", "short")


class TestACutThatKeepsNothingBackCommitsNothing:
    """TECHNICAL_DEBT 24, at the level the rule lives at.

    The width rule can drain the buffer, in one shape: the cut lands after
    the last space that FITS, and when that space is the buffer's final
    character -- a row that filled the width exactly, then a space that
    overflows by its own cell -- the cut is the whole of it. Committing
    then holds nothing back, and if the model's next delta opens with the
    newline, the newline rule commits a chunk that is only "\\n" and both
    draw paths render a blank row the replay does not have.

    The rule is in `_commit_ready` and `thinking_delta` rather than in
    `_split_committable`, and NOT in `markdown.width_split`/`plain_split`:
    `plain_split` shares `_plain_cut` with `plain_wrap`, which is the
    REPLAY's wrap, and moving that would move the rows this whole surface
    is measured against.
    """

    @staticmethod
    def _body(written):
        return [row for row in written if "venastine" not in row]

    def test_an_edge_row_waits_for_the_next_delta(self):
        transcript, written = _recording_transcript()
        transcript._wrap_width = lambda prefix="": 20

        transcript.stream_delta("x" * 20 + " ")

        assert not self._body(written), (
            "the row drained the buffer and was drawn anyway, so a newline "
            "in the next delta now has nothing to end")

    def test_and_the_newline_then_ends_it_rather_than_opening_a_row(self):
        transcript, written = _recording_transcript()
        transcript._wrap_width = lambda prefix="": 20

        transcript.stream_delta("x" * 20 + " ")
        transcript.stream_delta("\n")

        body = self._body(written)
        assert len(body) == 1, body
        assert body[0].startswith("x" * 20)

    def test_a_cut_that_does_keep_something_back_still_commits(self):
        """The `not rest` clause, and it needs its own case here.

        Drop it and EVERY width-rule commit is held, so a long paragraph
        stops streaming and §38's whole subject is undone -- and the two
        row-equality classes cannot see that at all, because a stream
        that commits nothing draws, at the flush, exactly the rows a
        written answer draws. Found by the mutation pass rather than by
        reading: the row equality and the progressive-rendering class are
        not interchangeable, and this rule needs both.
        """
        transcript, written = _recording_transcript()
        transcript._wrap_width = lambda prefix="": 20

        transcript.stream_delta("word " * 12)

        assert self._body(written), "a long paragraph drew nothing at all"

    def test_nothing_is_lost_when_the_stream_ends_there(self):
        """The hold is bounded by the flush, which draws the residual
        whole -- so the cost of holding is one delta, never a row."""
        transcript, written = _recording_transcript()
        transcript._wrap_width = lambda prefix="": 20

        transcript.stream_delta("x" * 20 + " ")

        assert transcript.flush_stream() == "x" * 20 + " "
        assert len(self._body(written)) == 1

    def test_a_drained_prefix_is_not_a_drained_buffer(self):
        """The `limit` clause, which is the half that is easy to drop.

        The split is handed the CAPPED prefix, so text held behind the cap
        is still pending. Here an unclosed `**` caps the commit and the
        prefix in front of it drains -- and holding would put back the
        regression the cap was built to remove: a paragraph in front of a
        held construct waiting for that construct to close.
        """
        transcript, written = _recording_transcript()
        transcript._wrap_width = lambda prefix="": 20

        transcript.stream_delta("x" * 20 + " **bold")

        body = self._body(written)
        assert len(body) == 1, body
        assert body[0].startswith("x" * 20)

    def test_the_thinking_path_holds_too(self):
        transcript, written = _recording_transcript()
        transcript._wrap_width = lambda prefix="": 20

        transcript.thinking_delta("y" * 20 + " ")
        held = [row for row in written if "y" in row]
        transcript.thinking_delta("\n")

        assert not held, "the reasoning row drained the buffer and drew"
        assert len([row for row in written if "y" in row]) == 1


# ===========================================================================
# ---- Thinking, shown inline (O7/O8) ---------------------------------------
# ===========================================================================

class TestThinkingRendersInline:

    def test_a_span_is_delimited_and_barred(self):
        transcript, written = _recording_transcript()

        transcript.thinking_delta("first thought\n")
        transcript.thinking_delta("second thought")
        transcript.end_thinking()

        assert any(THINKING_OPEN in row for row in written)
        assert any(THINKING_CLOSE in row for row in written)
        assert sum(THINKING_BAR in row for row in written) == 2, \
            "one bar per source line, not one per block"

    def test_the_entry_keeps_prose_not_furniture(self):
        """The bar and the delimiters are the RENDERER's, so /copy gets
        reasoning rather than box-drawing characters and a /theme replay
        re-derives them instead of replaying a string decorated once."""
        transcript, _ = _recording_transcript()
        transcript.thinking_delta("a thought\n")
        transcript.end_thinking()

        entries = [e for e in transcript._entries if e[0] == "thinking"]
        assert len(entries) == 1
        assert THINKING_BAR not in entries[0][1]
        assert "a thought" in transcript.as_text()

    def test_a_span_shorter_than_a_commit_boundary_still_renders(self):
        """A short thinking span never crosses a newline, so nothing is
        committed and end_thinking is the only thing that will ever draw
        it. Dropping it would make brief reasoning invisible while long
        reasoning worked."""
        transcript, written = _recording_transcript()

        transcript.thinking_delta("brief")
        transcript.end_thinking()

        assert any("brief" in row for row in written)

    def test_end_thinking_is_idempotent(self):
        """Every non-thinking event calls it, so most calls find nothing."""
        transcript, written = _recording_transcript()
        transcript.thinking_delta("x\n")
        transcript.end_thinking()
        written.clear()

        transcript.end_thinking()
        assert written == []

    def test_answer_text_closes_an_open_thinking_span(self):
        transcript, written = _recording_transcript()
        transcript.thinking_delta("reasoning\n")

        transcript.stream_delta("the answer\n")

        close = next(i for i, row in enumerate(written) if THINKING_CLOSE in row)
        answer = next(i for i, row in enumerate(written) if "the answer" in row)
        assert close < answer, "the answer was drawn inside the thinking block"

    def test_thinking_after_an_answer_closes_the_answer_span(self):
        """Interleaving is the normal shape on a tool-using turn: think,
        answer, call a tool, think again."""
        transcript, _ = _recording_transcript()
        transcript.stream_delta("part one\n")
        transcript.thinking_delta("more reasoning\n")
        transcript.end_thinking()
        transcript.stream_delta("part two\n")
        transcript.flush_stream()

        roles = [role for role, _ in transcript._entries]
        assert roles == ["assistant", "thinking", "assistant"]

    def test_the_remainder_of_a_committed_chunk_is_not_lost(self):
        """_write_thinking_chunk closes an open ANSWER, and routing that
        through flush_stream would re-enter end_thinking while
        _thinking_pending already holds the rest of this chunk -- emitting
        that remainder as a second entry and then dropping it. Hence
        _close_answer."""
        transcript, _ = _recording_transcript()
        transcript.stream_delta("answer\n")

        transcript.thinking_delta("line one\nleftover")
        transcript.end_thinking()

        thinking = [e for e in transcript._entries if e[0] == "thinking"]
        assert len(thinking) == 1
        assert thinking[0][1] == "line one\nleftover"

    def test_reset_drops_open_spans(self):
        """§27's rule: resuming a thread must not carry the previous one's
        state. An open span would put the next thread's first chunk into
        the last thread's entry."""
        transcript, _ = _recording_transcript()
        transcript.stream_delta("old thread\n")
        transcript.thinking_delta("old thinking\n")
        transcript.clear = lambda: None

        transcript.reset()

        assert transcript._entries == []
        assert transcript._stream_open is False
        assert transcript._thinking_open is False
        assert transcript._pending == ""
        assert transcript._thinking_pending == ""


# ===========================================================================
# ---- The label opens the turn (§43, RM1) ----------------------------------
# ===========================================================================

def _labels(written):
    """Indices of the rows carrying a `venastine ›` label."""
    return [i for i, row in enumerate(written) if LABEL in row]


class TestTheLabelOpensTheTurn:
    """§38 made reasoning visible and left the label where it was: on the
    ANSWER span. So a turn that thinks first drew the thinking block
    under `you ›` and `venastine ›` after it, which reads as the user
    having done the thinking and the model having answered without
    any."""

    def test_the_label_precedes_a_thinking_block(self):
        transcript, written = _recording_transcript()

        transcript.thinking_delta("weighing it up\n")
        transcript.end_thinking()
        transcript.stream_delta("the answer\n")

        label = next(i for i, row in enumerate(written) if LABEL in row)
        opened = next(i for i, row in enumerate(written)
                      if THINKING_OPEN in row)
        assert label < opened, "the reasoning was drawn above the label"

    def test_one_label_per_turn_across_reasoning_and_text(self):
        transcript, written = _recording_transcript()

        transcript.thinking_delta("weighing it up\n")
        transcript.end_thinking()
        transcript.stream_delta("the answer\n")
        transcript.flush_stream()

        assert len(_labels(written)) == 1

    def test_a_tool_line_does_not_re_open_a_label(self):
        """A tool call, a diff and a notice are all part of the turn the
        label already announced. Once per TURN is the rule; once per
        model span was the shape that put it after the reasoning."""
        transcript, written = _recording_transcript()

        transcript.thinking_delta("read the file first\n")
        transcript.stream_delta("Looking at config_loader.py.\n")
        transcript.write_role("tool", "▸ read  core/config_loader.py")
        transcript.thinking_delta("the tiers are harness > user > project\n")
        transcript.stream_delta("Here is what I found.\n")
        transcript.flush_stream()

        assert len(_labels(written)) == 1

    def test_the_next_user_message_retires_it(self):
        transcript, written = _recording_transcript()

        transcript.stream_delta("first answer\n")
        transcript.write_user("and now something else")
        transcript.thinking_delta("hmm\n")
        transcript.end_thinking()

        assert len(_labels(written)) == 2, \
            "the second turn inherited the first turn's label"

    def test_rerender_places_the_labels_where_the_live_render_did(self):
        """The property the rule is built on: placement is a pure
        function of the role sequence in `_entries`. RichLog cannot
        restyle a drawn row, so /theme replays the session -- and a
        replay that moves a label is the same defect as one that reflows
        a paragraph."""
        transcript, written = _recording_transcript()
        transcript.clear = lambda: None

        transcript.write_user("refactor the loader")
        transcript.thinking_delta("read the file first\n")
        transcript.stream_delta("Looking at it.\n")
        transcript.write_role("tool", "▸ read  core/config_loader.py")
        transcript.stream_delta("Here is what I found.\n")
        transcript.flush_stream()
        live_roles = [role for role, _ in transcript._entries]

        written.clear()
        transcript.rerender()

        assert [role for role, _ in transcript._entries] == live_roles
        assert len(_labels(written)) == 1
        label = _labels(written)[0]
        opened = next(i for i, row in enumerate(written)
                      if THINKING_OPEN in row)
        user = next(i for i, row in enumerate(written) if "you ›" in row)
        assert user < label < opened

    def test_reset_retires_the_label(self):
        """§27's rule again: a label left in force would make the first
        turn of the next thread the only one in the session without
        one."""
        transcript, _ = _recording_transcript()
        transcript.clear = lambda: None
        transcript.stream_delta("old thread\n")

        transcript.reset()

        assert transcript._label_in_force is False


class TestTheToolLineOpensTheTurn:
    """RM1, amended: a tool call is model output too. On a turn that
    OPENS with one -- the normal MCP shape, a call made before any
    prose -- the §43 opener set (reasoning, text) left the call under
    `you ›` with `venastine ›` below it, above the prose that
    eventually followed, so the call read as if the user had made it.
    The mid-turn half of the rule is unchanged and stays pinned by
    test_a_tool_line_does_not_re_open_a_label above."""

    def test_a_tool_line_first_in_the_turn_opens_the_label_above_itself(self):
        transcript, written = _recording_transcript()

        transcript.write_user("list my open pull requests")
        transcript.write_role(
            "tool", '▸ mcp__github__list_prs  {"state": "open"}')
        transcript.thinking_delta("two need review\n")
        transcript.stream_delta("Here are the open pulls.\n")
        transcript.flush_stream()

        assert len(_labels(written)) == 1
        label = _labels(written)[0]
        tool_row = next(i for i, row in enumerate(written)
                        if "▸ mcp__github__list_prs" in row)
        user = next(i for i, row in enumerate(written) if "you ›" in row)
        assert user < label < tool_row, (
            "the turn's first output was a tool call and the label "
            "did not open above it")

    def test_one_label_across_tool_batches(self):
        """A turn that calls, answers, calls again and answers once more
        is still ONE turn: the guard keeps every span after the first
        label from re-opening it."""
        transcript, written = _recording_transcript()

        transcript.write_user("check ci then file an issue")
        transcript.write_role("tool", "▸ mcp__ci__last_run  {}")
        transcript.thinking_delta("the run is red\n")
        transcript.stream_delta("CI is failing; filing an issue.\n")
        transcript.write_role(
            "tool", '▸ mcp__github__create_issue  {"title": "ci red"}')
        transcript.stream_delta("Filed as #7.\n")
        transcript.flush_stream()

        assert len(_labels(written)) == 1
        label = _labels(written)[0]
        first_call = next(i for i, row in enumerate(written)
                          if "▸ mcp__ci__last_run" in row)
        assert label < first_call

    def test_a_tool_first_turn_is_labelled_without_thinking(self):
        """The shape with show_thinking off: the app never forwards
        thinking deltas, so the tool call is the first thing the widget
        sees of the turn at all."""
        transcript, written = _recording_transcript()

        transcript.write_user("what changed upstream")
        transcript.write_role("tool", "▸ fetch_url  https://example.com/relnotes")
        transcript.stream_delta("Three changes landed.\n")
        transcript.flush_stream()

        assert len(_labels(written)) == 1
        label = _labels(written)[0]
        tool_row = next(i for i, row in enumerate(written)
                        if "▸ fetch_url" in row)
        assert label < tool_row

    def test_a_bare_tool_error_line_does_not_open_the_label(self):
        """`tool_error` stays exempt: a failure line is the tool's
        outcome rather than the model speaking, and in the one shape
        where it can lead a turn -- a lost call id, so no call line
        above it -- the model's next prose is what deserves the
        label."""
        transcript, written = _recording_transcript()

        transcript.write_user("run the migration")
        transcript.write_role(
            "tool_error", "  ✗ mcp__db__migrate  connection refused")
        transcript.stream_delta(
            "The database was unreachable; I stopped there.\n")
        transcript.flush_stream()

        assert len(_labels(written)) == 1
        label = _labels(written)[0]
        error_row = next(i for i, row in enumerate(written)
                         if "✗ mcp__db__migrate" in row)
        assert label > error_row, (
            "the failure line opened the label; the answer that "
            "follows is the model speaking, not the error")

    def test_rerender_places_the_tool_first_label_where_the_live_render_did(self):
        """The §43 property over the amended opener set: the replay must
        put the label above the tool line exactly where the live render
        did."""
        transcript, written = _recording_transcript()
        transcript.clear = lambda: None

        transcript.write_user("what changed upstream")
        transcript.write_role("tool", "▸ fetch_url  https://example.com/relnotes")
        transcript.stream_delta("Three changes landed.\n")
        transcript.flush_stream()
        live_roles = [role for role, _ in transcript._entries]

        written.clear()
        transcript.rerender()

        assert [role for role, _ in transcript._entries] == live_roles
        assert len(_labels(written)) == 1
        label = _labels(written)[0]
        tool_row = next(i for i, row in enumerate(written)
                        if "▸ fetch_url" in row)
        user = next(i for i, row in enumerate(written) if "you ›" in row)
        assert user < label < tool_row


class TestThePipelineToolLine:
    """The research pipeline's tool lines carry their own role so the
    amendment above cannot reach them: the run's label belongs to the
    report, and batch 48's copy shape survives the rename."""

    def test_a_pipeline_tool_line_never_opens_the_label(self):
        transcript, written = _recording_transcript()

        transcript.write_user("/research quantum error correction")
        transcript.write_role("pass", "→ Pass 1 (scope)")
        transcript.write_role(
            "pipeline_tool", '  ▸ web_search  "quantum error correction"')
        transcript.write_role("pass_done", "← Pass 1 (scope)")
        transcript.write_answer(
            "Error correction advanced on three fronts.\n")

        assert len(_labels(written)) == 1
        label = _labels(written)[0]
        tool_row = next(i for i, row in enumerate(written)
                        if "▸ web_search" in row)
        report = next(i for i, row in enumerate(written)
                      if "Error correction advanced" in row)
        assert tool_row < label, (
            "the pipeline tool call opened the label; the run's label "
            "belongs to the report")
        assert label < report

    def test_a_pipeline_tool_line_renders_with_the_tool_style(self, monkeypatch):
        """The alias is the whole point of the dedicated branch: the
        else-branch styles by the role's own name, and `pipeline_tool`
        has no palette entry of its own -- without the branch the line
        would go out unstyled. A marker palette makes the difference
        visible outside a running app."""
        import tui.widgets as widgets_mod
        transcript, written = _recording_objects()
        monkeypatch.setattr(
            widgets_mod, "_styles_for", lambda _w: {"tool": "bold cyan"})

        transcript.write_role("pipeline_tool", "  ▸ web_search  q")

        row = next(r for r in written if "▸ web_search" in r.plain)
        assert row.style == "bold cyan"


# ===========================================================================
# ---- The app wiring (pilot) -----------------------------------------------
# ===========================================================================

class TestTheAppRoutesThinking:

    @pytest.mark.asyncio
    async def test_show_thinking_defaults_on(self):
        """Absent-means-shown (O6). The loader deliberately invents no
        default, so this is the only place the answer lives."""
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        assert app._show_thinking is True

    @pytest.mark.asyncio
    async def test_a_settings_false_hides_it(self):
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model",
                           {"tui": {"show_thinking": False}})
        assert app._show_thinking is False

    @pytest.mark.asyncio
    async def test_a_thinking_delta_reaches_the_transcript_when_shown(self):
        from tui.app import LoopEventMessage, VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            transcript = app._transcript
            app.post_message(LoopEventMessage(
                LoopEvent(thinking_delta="weighing it up\n")))
            assert await settle(
                pilot,
                lambda: any(role == "thinking"
                            for role, _ in transcript._entries)
            ), "the thinking delta never reached the transcript"
            assert app.query_one(
                "#thinking-indicator", ThinkingIndicator).display is False

    @pytest.mark.asyncio
    async def test_a_thinking_delta_raises_the_indicator_when_hidden(self):
        from tui.app import LoopEventMessage, VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model",
                           {"tui": {"show_thinking": False}})
        async with app.run_test() as pilot:
            transcript = app._transcript
            indicator = app.query_one("#thinking-indicator", ThinkingIndicator)
            app.post_message(LoopEventMessage(
                LoopEvent(thinking_delta="weighing it up\n")))
            assert await settle(pilot, lambda: indicator.display is True), \
                "the indicator never appeared"
            assert not [e for e in transcript._entries if e[0] == "thinking"], \
                "hidden thinking still wrote to the transcript"

    @pytest.mark.asyncio
    async def test_the_first_token_delta_ends_the_span(self):
        """Both forms end through one _end_thinking(), so a flipped
        setting cannot leave one of them running."""
        from tui.app import LoopEventMessage, VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model",
                           {"tui": {"show_thinking": False}})
        async with app.run_test() as pilot:
            indicator = app.query_one("#thinking-indicator", ThinkingIndicator)
            app.post_message(LoopEventMessage(LoopEvent(thinking_delta="hm\n")))
            assert await settle(pilot, lambda: indicator.display is True)

            app.post_message(LoopEventMessage(LoopEvent(token_delta="answer\n")))
            assert await settle(pilot, lambda: indicator.display is False), \
                "the indicator outlived the reasoning it was reporting"

    @pytest.mark.asyncio
    async def test_a_tool_call_ends_the_span(self):
        from tui.app import LoopEventMessage, VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model",
                           {"tui": {"show_thinking": False}})
        async with app.run_test() as pilot:
            indicator = app.query_one("#thinking-indicator", ThinkingIndicator)
            app.post_message(LoopEventMessage(LoopEvent(thinking_delta="hm\n")))
            assert await settle(pilot, lambda: indicator.display is True)

            app.post_message(LoopEventMessage(LoopEvent(tool_call_start={
                "id": "t1", "name": "web_search", "input": {"query": "x"}})))
            assert await settle(pilot, lambda: indicator.display is False)

    @pytest.mark.asyncio
    async def test_a_token_delta_paints_before_the_turn_finishes(self):
        """The regression, end to end through the app rather than at the
        widget: a delta arriving mid-turn has to be visible without
        anything having called flush_stream."""
        from tui.app import LoopEventMessage, VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            transcript = app._transcript
            app.post_message(LoopEventMessage(
                LoopEvent(token_delta="a visible line\n")))
            assert await settle(
                pilot,
                lambda: any(text.startswith("a visible line")
                            for role, text in transcript._entries
                            if role == "assistant")
            ), "no answer text was on screen before the turn ended"


class TestAStreamedAnswerRendersLikeAWrittenOne:
    """The strongest thing §38 can assert, and the one that keeps the two
    paths honest: the SAME text, streamed in pieces or written whole, must
    produce identical rows.

    It has to hold because both paths are live at once. `rerender()`
    replays `_entries` through the whole-text path, so any divergence means
    a `/theme` mid-session reflows a transcript it was only meant to
    recolour -- and the divergence would be invisible to every assertion
    that reads `_entries` rather than the screen, which is §27's own
    "asserted on state rather than on what reached the screen" lesson.

    Three real divergences were found this way and fixed at the producer:
    a wrap width guessed from `content_size` instead of RichLog's own
    `max(scrollable_content_region.width, min_width)`, a trailing newline
    Rich renders as an extra empty row, and the structural newlines either
    side of a fence.
    """

    # Issue #411. Start with a paragraph so the stream is already open
    # when the final table, pipe line or unclosed fence arrives.
    FINAL_TABLE = (
        "The costs:\n\n"
        "| Pass | Calls |\n"
        "|---|---|\n"
        "| 1 | 4 |")
    PROSE_WITH_PIPE = "Choose one:\n\nred | blue"
    UNCLOSED_FENCE = "Try this:\n\n```py\nx = 1"

    CASES = {
        "one line": "One short line.",
        "paragraphs": (
            "There are two problems here and only one of them is in the "
            "renderer, which is the part everybody looks at first.\n\nThe "
            "transcript buffers every delta until a boundary arrives, and "
            "reasoning never enters the harness at all."),
        "a trailing newline": "Ends with a newline.\n",
        "a list": "Two things:\n\n- the buffer\n- the capture\n\nBoth fixed.",
        "a fenced block": (
            "Here is the offending method:\n\n"
            "```python\n"
            "def stream_delta(self, delta: str) -> None:\n"
            "    self._pending += delta\n"
            "```\n\n"
            "That is the whole of it.\n"),
        # Batch 53. The four constructs the commit cap holds, each in the
        # shape that made the batch necessary. A table is the reported
        # defect; the inline marks are the reason the width rule had to
        # start measuring RENDERED cells, since `**bold**` is four cells
        # narrower drawn than written and a source-column cut therefore
        # lands where Rich would not have wrapped.
        "a table": (
            "The skills, by domain:\n\n"
            "| Domain | Skills |\n"
            "|---|---|\n"
            "| math | `proof-writing`, `numerical-methods` |\n"
            "| software | `code-review`, `debugging` |\n"
            "\n"
            "Loaded with `load_skill`.\n"),
        "a table with alignment": (
            "| Pass | Calls | Cost |\n"
            "|:--|:-:|--:|\n"
            "| 1 | 4 | 12k |\n"
            "| 3b | 0 | 0 |\n"),
        "a heading": (
            "# Harness showcase\n\n"
            "Three layers, mapped first.\n\n"
            "## Live demo\n\n"
            "The Gaussian integral is the canonical test.\n"),
        "inline marks in a long paragraph": (
            "The **transcript** buffers every delta until a boundary "
            "arrives, and `stream_delta` is where anyone chasing streaming "
            "latency should look first -- the **answer** is the two rules "
            "in the class docstring, not the `flush_stream` call.\n"),
        "a mark spanning a wrap boundary": (
            "one two three four five six seven eight nine ten **eleven "
            "twelve thirteen** fourteen fifteen sixteen seventeen.\n"),
        # Batch 58. The list item is the batch's own construct and the
        # rest are the shapes that made it risky -- each one a place
        # where the live path and the replay could disagree about what a
        # line IS.
        "a list item that wraps": (
            "Two things:\n\n"
            "- the buffer holds every delta until a boundary arrives, "
            "which is why a plain answer showed nothing at all\n"
            "- the capture\n\n"
            "Both fixed.\n"),
        "an ordered list that wraps": (
            "Steps:\n\n"
            "1. Read the file and then measure the width of the row "
            "before deciding where the wrap should land.\n"
            "2. Commit.\n"),
        "a nested list": "- outer one\n  - inner one\n  - inner two\n",
        "a four-space nest": "1. outer\n    - four space nested item\n",
        "an indented code sample": (
            "Like this:\n\n"
            "    x = a ** b ** c\n"
            "    # a comment\n\n"
            "Done.\n"),
        "a url in prose": (
            "See [the docs](https://textual.textualize.io/guide/widgets/) "
            "for more, or just https://example.com/x instead.\n"),
        "emphasis and strike": (
            "This is *emphasis*, this is ~~struck~~, and 2*3*4 stays.\n"),
        # The shipped defect this batch fixes. At this exact prefix length
        # the wrap boundary falls immediately before the `# ` token, so
        # the committed fragment used to render as a HEADING and swallow
        # the hash -- which a /theme replay then put back. Pinned at the
        # length that reproduces it rather than at a shape that might.
        "a hash at a wrap boundary": (
            "word0 word1 word2 word3 word4 word5 word6 word7 word8 word9 "
            "word10 word11 wor # 42 is the issue number and the rest "
            "continues on.\n"),
        # Past HOLD_LIMIT the cap gives up and the line stops being an
        # item on BOTH paths, which is the only reason these rows can
        # still be equal.
        "a list item past the hold limit": (
            "- " + ("filler word here " * 80) + "and the end of it.\n"),
        # Issue #427. Two renderable blocks with no blank line between
        # them split to [CodeBlock, "\n", CodeBlock]; the lone "\n" is
        # structural and must draw nothing, not a blank row. A blank line
        # between them ("\n\n") is one real row and must stay.
        "adjacent fenced blocks": (
            "```py\n"
            "x = 1\n"
            "```\n"
            "```py\n"
            "y = 2\n"
            "```\n"),
        "a table directly before a fence": (
            "| Name | Value |\n"
            "|---|---|\n"
            "| x | 1 |\n"
            "```py\n"
            "y = 2\n"
            "```\n"),
        "a fence directly before a table": (
            "```py\n"
            "y = 2\n"
            "```\n"
            "| Name | Value |\n"
            "|---|---|\n"
            "| x | 1 |\n"),
        "fenced blocks with a blank line between": (
            "```py\n"
            "x = 1\n"
            "```\n\n"
            "```py\n"
            "y = 2\n"
            "```\n"),
        # A table is held until something follows it, so the flush is what
        # draws one that ends an answer. It kept the last newline, which
        # drew a blank row under the table that a replay did not have.
        "a table that ends an answer": FINAL_TABLE + "\n",
        "a table followed by a blank line": FINAL_TABLE + "\n\n",
        # A pipe in prose could still be a table header until the next line.
        "a final line with a pipe": PROSE_WITH_PIPE + "\n",
        "a blank line after prose with a pipe": PROSE_WITH_PIPE + "\n\n",
        "an unclosed fence": UNCLOSED_FENCE + "\n",
        "an unclosed fence ending in a blank line": UNCLOSED_FENCE + "\n\n",
    }

    @staticmethod
    async def _rows(text, streamed):
        from tui.app import LoopEventMessage, VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 40)) as pilot:
            transcript = app._transcript
            transcript.clear()
            transcript._entries.clear()
            if streamed:
                # Five characters at a time: small enough that a boundary
                # lands mid-word, mid-fence and mid-blank-line.
                for i in range(0, len(text), 5):
                    app.post_message(LoopEventMessage(
                        LoopEvent(token_delta=text[i:i + 5])))
                await pilot.pause()
                assert transcript.flush_stream() == text
                assert transcript.last_answer() == text
            else:
                transcript.write_answer(text)
            await pilot.pause()
            return [strip.text.rstrip() for strip in transcript.lines]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("name", list(CASES))
    async def test_the_two_paths_agree(self, name):
        text = self.CASES[name]
        streamed = await self._rows(text, True)
        assert streamed == await self._rows(text, False)
        if text.endswith("\n\n"):
            assert streamed[-1] == "" and streamed[-2] != "", streamed

    # -- TECHNICAL_DEBT 24 -------------------------------------------------
    #
    # Its own cases rather than two more CASES entries, because the shape
    # needs deltas chosen rather than cut every five characters: the edge
    # row has to be COMMITTED and the newline has to open the delta after
    # it. The text is built from the measured width at run time for the
    # reason the hash case above is pinned at the length that reproduces
    # it -- a literal would stop reproducing the day the padding changes,
    # and would go on passing.

    @staticmethod
    async def _edge_rows(after: str, streamed: bool):
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 40)) as pilot:
            transcript = app._transcript
            transcript.clear()
            transcript._entries.clear()
            width = transcript._wrap_width()
            head = "x" * width + " "
            if streamed:
                transcript.stream_delta(head)
                transcript.stream_delta(after)
                transcript.flush_stream()
            else:
                transcript.write_answer(head + after)
            await pilot.pause()
            return [strip.text.rstrip() for strip in transcript.lines]

    @staticmethod
    def _gap(rows) -> int:
        """Rows between the edge row and the one after it."""
        edge = next(i for i, row in enumerate(rows) if row.startswith("xxx"))
        tail = next(i for i, row in enumerate(rows) if "tail" in row)
        return tail - edge - 1

    @pytest.mark.asyncio
    async def test_a_newline_after_a_row_that_filled_the_width(self):
        """The defect: the row drained the buffer, so the newline arrived
        as a chunk of its own and drew the blank line between paragraphs
        for a paragraph that had not ended."""
        streamed = await self._edge_rows("\ntail text", True)

        assert streamed == await self._edge_rows("\ntail text", False)
        assert self._gap(streamed) == 0, streamed

    @pytest.mark.asyncio
    async def test_and_a_real_blank_line_after_one_still_draws(self):
        """The control, and it is not optional: swallowing every newline
        that follows an edge row would pass the test above and eat a
        paragraph break, which is the failure the register warns about."""
        streamed = await self._edge_rows("\n\ntail text", True)

        assert streamed == await self._edge_rows("\n\ntail text", False)
        assert self._gap(streamed) == 1, streamed


class TestStreamedThinkingRendersLikeReplayedThinking:
    """The class above's rule, for the reasoning span.

    A replay -- `rerender()` for a /theme, a resumed thread, the thread
    viewer -- hands `_write_thinking_lines` the whole entry, and it used to
    write each source line as ONE Text: Rich soft-wrapped it and every
    continuation row came out with no bar. Measured before the fix on a
    160-column pane: seven rows streamed with the bar on three, the same
    seven replayed with the bar on one.

    Equality alone cannot hold this, because the newline rule commits a long
    line uncut on the LIVE path too, so both paths could be equally barless.
    Every body row carrying the bar is asserted beside it.
    """

    LONG = "reasoning about the width of a row " * 12

    CASES = {
        "one long paragraph": LONG,
        "a long paragraph ending in a newline": LONG + "\n",
        "two paragraphs": LONG + "\n\n" + LONG,
        "a token wider than a row": (
            "see https://example.com/" + "x" * 150 + " and then more words"),
        "double-width glyphs": "漢字 " * 60,
    }

    @staticmethod
    def _body(rows):
        """Rows that carry reasoning: not the label, the delimiters or the
        blank row above the label."""
        return [row for row in rows
                if row.strip() and LABEL not in row
                and THINKING_OPEN not in row and THINKING_CLOSE not in row]

    @staticmethod
    async def _rows(text, streamed, *, chunk=5):
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 40)) as pilot:
            transcript = app._transcript
            transcript.clear()
            transcript._entries.clear()
            if streamed:
                for i in range(0, len(text), chunk):
                    transcript.thinking_delta(text[i:i + chunk])
                transcript.end_thinking()
            else:
                # The replay path: what rerender() and a resumed thread do
                # with the entry the live path recorded.
                transcript._emit("thinking", text)
            await pilot.pause()
            return [strip.text for strip in transcript.lines]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("name", list(CASES))
    async def test_the_two_paths_agree(self, name):
        text = self.CASES[name]
        streamed = await self._rows(text, True)
        assert streamed == await self._rows(text, False)
        assert all(THINKING_BAR in row for row in self._body(streamed))

    # -- TECHNICAL_DEBT 24, the reasoning half -----------------------------
    #
    # The same shape one grammar over, and it draws worse: a chunk that is
    # only a newline reaches `_write_thinking_lines` as a bar with nothing
    # beside it. `plain_wrap` has refused to draw that row since batch 90
    # ("a cut at the very END of the line closes the last row rather than
    # opening an empty one") -- the REPLAY side of this defect, fixed
    # while the commit side went on producing it.

    @staticmethod
    async def _edge_rows(after: str, streamed: bool):
        from tui.app import VenastineApp
        from tui.widgets import THINKING_BAR, THINKING_INDENT

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 40)) as pilot:
            transcript = app._transcript
            transcript.clear()
            transcript._entries.clear()
            width = transcript._wrap_width(THINKING_INDENT + THINKING_BAR)
            head = "y" * width + " "
            if streamed:
                transcript.thinking_delta(head)
                transcript.thinking_delta(after)
                transcript.end_thinking()
            else:
                transcript._emit("thinking", head + after)
            await pilot.pause()
            return [strip.text.rstrip() for strip in transcript.lines]

    @staticmethod
    def _gap(rows) -> int:
        edge = next(i for i, row in enumerate(rows) if "yyy" in row)
        tail = next(i for i, row in enumerate(rows) if "tail" in row)
        return tail - edge - 1

    @pytest.mark.asyncio
    async def test_a_newline_after_a_row_that_filled_the_width(self):
        streamed = await self._edge_rows("\ntail thought", True)

        assert streamed == await self._edge_rows("\ntail thought", False)
        assert self._gap(streamed) == 0, streamed

    @pytest.mark.asyncio
    async def test_and_a_real_blank_line_after_one_still_draws(self):
        streamed = await self._edge_rows("\n\ntail thought", True)

        assert streamed == await self._edge_rows("\n\ntail thought", False)
        assert self._gap(streamed) == 1, streamed

    @pytest.mark.asyncio
    async def test_a_long_line_committed_by_its_newline_keeps_the_bar(self):
        """ONE delta carrying a long line and its newline. The newline rule
        commits everything through the last newline uncut, which was the
        live path's own way to a barless row."""
        text = self.LONG + "\n"
        body = self._body(await self._rows(text, True, chunk=len(text)))
        assert len(body) > 1, "the line fit one row, so this pins nothing"
        assert all(THINKING_BAR in row for row in body)


class TestTheThinkingCommand:

    @pytest.mark.asyncio
    async def test_thinking_off_then_on(self):
        from tui.app import VenastineApp, _cmd_thinking

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            _cmd_thinking(app, "off")
            await pump(pilot, 2)
            assert app._show_thinking is False

            _cmd_thinking(app, "on")
            await pump(pilot, 2)
            assert app._show_thinking is True

    @pytest.mark.asyncio
    async def test_an_unknown_argument_changes_nothing(self):
        from tui.app import VenastineApp, _cmd_thinking

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            _cmd_thinking(app, "maybe")
            await pump(pilot, 2)
            assert app._show_thinking is True

    @pytest.mark.asyncio
    async def test_turning_it_off_closes_the_live_span(self):
        """Closed BEFORE the flag moves, so the span ends in the form it
        was drawn in rather than half in each."""
        from tui.app import LoopEventMessage, VenastineApp, _cmd_thinking

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            transcript = app._transcript
            app.post_message(LoopEventMessage(
                LoopEvent(thinking_delta="mid thought\n")))
            assert await settle(
                pilot, lambda: transcript._thinking_open is True)

            _cmd_thinking(app, "off")
            await pump(pilot, 2)
            assert transcript._thinking_open is False


class TestTheIndicator:

    def test_animations_off_renders_a_static_frame(self):
        """tui.animations is the master switch (RavenPanel's rule): with
        it off the indicator still says what is happening, it just does
        not move."""
        indicator = ThinkingIndicator(animations=False)
        rendered = []
        indicator.update = lambda content="": rendered.append(str(content))

        indicator.start()

        assert rendered and "thinking" in rendered[-1]
        assert indicator._timer is None

    def test_start_is_idempotent(self):
        indicator = ThinkingIndicator(animations=False)
        indicator.update = lambda content="": None
        indicator.start()
        indicator._frame = 2

        indicator.start()
        assert indicator._frame == 2, \
            "a second start reset a running animation"

    def test_stop_hides_it(self):
        indicator = ThinkingIndicator(animations=False)
        indicator.update = lambda content="": None
        indicator.start()

        indicator.stop()
        assert indicator.display is False


# ===========================================================================
# ---- Lists, drawn (batch 58) ----------------------------------------------
# ===========================================================================

async def _drawn(text, size=(84, 40)):
    """The rows a written answer puts on screen, with their styles.

    Through a running app rather than a recording `write`, because the
    hanging indent is a property of the ROWS: a recorder sees one `Text`
    with newlines in it and cannot tell whether the terminal will draw
    them where the replay would.
    """
    from tui.app import VenastineApp

    app = VenastineApp("ANTHROPIC", "test-model", {})
    async with app.run_test(size=size) as pilot:
        transcript = app._transcript
        transcript.clear()
        transcript._entries.clear()
        transcript.write_answer(text)
        await pilot.pause()
        return [[(segment.text, str(segment.style))
                 for segment in strip._segments]
                for strip in transcript.lines if strip.text.strip()]


def _texts(rows):
    return ["".join(text for text, _style in row).rstrip() for row in rows]


class TestAListItemHangsUnderItsMarker:
    """The defect the batch exists for. A wrapped item used to return to
    column 0, so its second row read as a new paragraph -- and structure
    dissolved exactly when items were long, which is the common case.

    Drawn rows rather than the entry log, for §27's reason: an assertion
    that reads `_entries` would pass on a transcript that renders nothing
    at all.
    """

    @pytest.mark.asyncio
    async def test_the_second_row_starts_at_the_markers_text(self):
        rows = _texts(await _drawn(
            "- the buffer holds every delta until a boundary arrives, which "
            "is why a plain answer showed nothing at all\n"))

        assert rows[1].startswith("- the buffer")
        assert rows[2].startswith("  ") and not rows[2].startswith("   ")

    @pytest.mark.asyncio
    async def test_an_ordered_item_hangs_under_its_own_number(self):
        """Three columns rather than two: the indent is the column the
        item's TEXT starts at, so it moves with the marker's width."""
        rows = _texts(await _drawn(
            "1. Read the file and then measure the width of the row before "
            "deciding where the wrap should land.\n"))

        assert rows[1].startswith("1. Read")
        assert rows[2].startswith("   the") and not rows[2].startswith("    ")

    @pytest.mark.asyncio
    async def test_a_nested_item_keeps_its_own_indent(self):
        rows = _texts(await _drawn("- outer\n  - inner\n"))

        assert rows[1] == "- outer"
        assert rows[2] == "  - inner"

    @pytest.mark.asyncio
    async def test_a_four_space_nest_renders_flat(self):
        """The stated price of the stateless indent rule, pinned so it
        stays a decision. Two-space nesting renders; four-space does not,
        because at four columns nothing is read into the line at all."""
        rows = _texts(await _drawn("1. outer\n    - four space nest\n"))

        assert rows[2] == "    - four space nest"

    @pytest.mark.asyncio
    async def test_the_marker_is_the_character_the_model_wrote(self):
        """No glyph substitution. Nothing on screen is a character
        nobody typed -- the same rule that keeps a URL visible."""
        rows = _texts(await _drawn("* star\n+ plus\n- dash\n"))

        assert rows[1:4] == ["* star", "+ plus", "- dash"]

    @pytest.mark.asyncio
    async def test_the_marker_recedes_and_the_text_does_not(self):
        rows = await _drawn("- the item\n")
        marker, body = rows[1][0], rows[1][1]

        assert marker[0] == "- "
        assert marker[1] and marker[1] != body[1], \
            "the marker took the same style as the text it places"

    @pytest.mark.asyncio
    async def test_copy_still_hands_back_the_markdown(self):
        """`_entries` keeps what the model wrote, so the hanging indent is
        the RENDERER's and /copy is unaffected -- the same contract the
        thinking bar and the diff gutter keep."""
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 40)) as pilot:
            transcript = app._transcript
            transcript.clear()
            transcript._entries.clear()
            transcript.write_answer("- one\n- two\n")
            await pilot.pause()

            assert "- one\n- two" in transcript.as_text()


class TestAnIndentedSampleIsLeftAlone:

    @pytest.mark.asyncio
    async def test_its_operators_survive(self):
        """Batch 53 drew ` b ` in bold here and ate four characters that
        were never markup. Asserted on the ROW, because the eaten
        asterisks are only missing on screen."""
        rows = _texts(await _drawn("Like this:\n\n    x = a ** b ** c\n"))

        assert "    x = a ** b ** c" in rows


# ===========================================================================
# ---- Links (batch 58) -----------------------------------------------------
# ===========================================================================

def _armed(app):
    """Every screen cell carrying a URL, as `(x, y, url)`."""
    out = []
    for y in range(app.size.height):
        for x in range(app.size.width):
            style = app.screen.get_style_at(x, y)
            if style and style.meta.get("url"):
                out.append((x, y, style.meta["url"]))
    return out


class TestOnlyTheURLIsClickable:
    """The security rule, asserted where it can actually be checked.

    `[label](url)` is not a construct: the URL is detected wherever it
    appears and the label stays prose, so the only armed cells on screen
    are the URL's own. A rogue model has no name to hide a target behind,
    and that has to be true of the DRAWN cells rather than of the parse.
    """

    @pytest.mark.asyncio
    async def test_the_armed_cells_are_the_url_and_nothing_else(self):
        from tui.app import VenastineApp

        url = "https://example.com/a"
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 40)) as pilot:
            app._transcript.clear()
            app._transcript._entries.clear()
            app._transcript.write_answer(f"See [docs]({url}) now.")
            await pilot.pause()
            cells = _armed(app)

            assert len(cells) == len(url)
            assert {found for _x, _y, found in cells} == {url}

    @pytest.mark.asyncio
    async def test_ctrl_click_opens_it(self, monkeypatch):
        opened = []
        monkeypatch.setattr(Transcript, "open_url",
                            lambda self, url: opened.append(url))
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 40)) as pilot:
            app._transcript.clear()
            app._transcript._entries.clear()
            app._transcript.write_answer("See https://example.com/a now.")
            await pilot.pause()
            x, y, _url = _armed(app)[0]
            region = app._transcript.region

            await pilot.click(Transcript,
                              offset=(x - region.x, y - region.y),
                              control=True)
            await pilot.pause()

            assert opened == ["https://example.com/a"]

    @pytest.mark.asyncio
    async def test_a_plain_click_opens_nothing(self, monkeypatch):
        """Ctrl is the terminal's own convention for a link, and it is
        what keeps a click while reading from launching a browser."""
        opened = []
        monkeypatch.setattr(Transcript, "open_url",
                            lambda self, url: opened.append(url))
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 40)) as pilot:
            app._transcript.clear()
            app._transcript._entries.clear()
            app._transcript.write_answer("See https://example.com/a now.")
            await pilot.pause()
            x, y, _url = _armed(app)[0]
            region = app._transcript.region

            await pilot.click(Transcript,
                              offset=(x - region.x, y - region.y))
            await pilot.pause()

            assert opened == []

    @pytest.mark.asyncio
    async def test_a_ctrl_click_beside_the_url_opens_nothing(self, monkeypatch):
        opened = []
        monkeypatch.setattr(Transcript, "open_url",
                            lambda self, url: opened.append(url))
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 40)) as pilot:
            app._transcript.clear()
            app._transcript._entries.clear()
            app._transcript.write_answer("See https://example.com/a now.")
            await pilot.pause()
            x, y, _url = _armed(app)[0]
            region = app._transcript.region

            await pilot.click(Transcript,
                              offset=(x - region.x - 2, y - region.y),
                              control=True)
            await pilot.pause()

            assert opened == []

    @pytest.mark.asyncio
    async def test_a_homograph_url_renders_and_is_not_armed(self):
        """Visible, copyable, inert. "The visible text is the target" is
        no defence when the visible form is a lie, so a URL that is not
        plain ASCII is drawn and left unarmed."""
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 40)) as pilot:
            app._transcript.clear()
            app._transcript._entries.clear()
            app._transcript.write_answer("See https://аpple.com now.")
            await pilot.pause()

            assert _armed(app) == []
            assert any("аpple.com" in strip.text
                       for strip in app._transcript.lines)


class TestNoTestReachesARealBrowser:
    """Batch 207. `tests/conftest.py`'s autouse `browser_opens` is the only
    thing between a test that follows a link and a real browser tab, and
    17 real OpenAI sign-in tabs a run is what its absence cost. Pinned here,
    beside the opener it stands in front of.

    Each check reads the stand-in's marker BEFORE anything is opened, so a
    removed fixture fails these tests instead of opening a tab from them.
    """

    def test_every_module_level_opener_is_the_stand_in(self):
        """Requests nothing, so it is the AUTOUSE that is checked: a test
        that asked for the fixture by name would pass without it."""
        import webbrowser

        for name in ("open", "open_new", "open_new_tab"):
            assert getattr(getattr(webbrowser, name),
                           "stands_in_for_the_browser", False), name

    @pytest.mark.asyncio
    async def test_the_transcripts_opener_reaches_it(self, browser_opens):
        """The real path, thread worker included: what a ctrl+click or a
        sign-in does, down to the `webbrowser.open` call."""
        import webbrowser

        from tui.app import VenastineApp

        assert getattr(webbrowser.open, "stands_in_for_the_browser", False)
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test() as pilot:
            app._transcript.open_url("https://example.com/a")
            assert await settle(pilot, lambda: browser_opens)
        assert browser_opens == ["https://example.com/a"]


class TestOpenURLRefusesWhatItShould:
    """The check is re-asked at the point of ACTION rather than trusted
    from render time: a style in a RichLog outlives the text that made it,
    and the moment that matters is the one where a browser would start."""

    @pytest.mark.parametrize("url", [
        "file:///etc/passwd", "javascript:alert(1)", "ftp://x.com/a",
        "https://аpple.com", None, "",
    ])
    def test_it_opens_nothing(self, url, monkeypatch):
        called = []
        monkeypatch.setattr("tui.widgets.webbrowser.open",
                            lambda target: called.append(target) or True)
        transcript = Transcript()

        transcript.open_url(url)

        assert called == []


async def _drawn_streamed(text, size=(84, 40)):
    """`_drawn`, but the answer arrives five characters at a time."""
    from tui.app import LoopEventMessage, VenastineApp

    app = VenastineApp("ANTHROPIC", "test-model", {})
    async with app.run_test(size=size) as pilot:
        transcript = app._transcript
        transcript.clear()
        transcript._entries.clear()
        for index in range(0, len(text), 5):
            app.post_message(LoopEventMessage(
                LoopEvent(token_delta=text[index:index + 5])))
        await pilot.pause()
        transcript.flush_stream()
        await pilot.pause()
        return [[(segment.text, str(segment.style))
                 for segment in strip._segments]
                for strip in transcript.lines if strip.text.strip()]


class TestPastTheHoldLimitTheStreamDrawsProseToo:
    """What `forced` buys, and it is invisible to a comparison of TEXT.

    Past HOLD_LIMIT the cap gives up on the hold, and the fragment it
    releases still OPENS with a marker. Without `forced` reaching the
    renderer, the live path draws that fragment as a list item -- styled
    marker, body wrapped to the content column -- while the replay, which
    sees the whole over-long line, draws prose. The rows can still read
    identically, because the released fragment is one row wide either
    way. The marker's STYLE is where the two paths part, so that is what
    this asserts.
    """

    LONG = "- " + ("filler word here " * 80) + "and the end of it.\n"
    SHORT = "- a short item\n"

    @pytest.mark.asyncio
    async def test_a_short_item_has_its_marker_as_its_own_styled_span(self):
        rows = await _drawn_streamed(self.SHORT)
        marker = rows[1][0]

        assert marker[0] == "- "
        assert marker[1] not in ("None", "none"), \
            "the marker went out with no style of its own"

    @pytest.mark.asyncio
    async def test_an_over_long_one_does_not(self):
        rows = await _drawn_streamed(self.LONG)

        assert rows[1][0][0].startswith("- filler"), (
            "the released fragment was drawn as a list item -- its marker "
            "came out as its own span, which the replay never does")

    @pytest.mark.asyncio
    async def test_the_two_paths_agree_on_styles_and_not_just_rows(self):
        """The strongest form of the batch-38 property, run on the one
        case where the text alone cannot tell the paths apart."""
        assert await _drawn_streamed(self.LONG) == await _drawn(self.LONG)


# ===========================================================================
# ---- A URL in a tool line (batch 65, TECHNICAL_DEBT 16) -------------------
# ===========================================================================

async def _harness_line(role, text, links=(), size=(110, 30)):
    """One harness-drawn line on screen: its armed cells and its rows."""
    from tui.app import VenastineApp

    app = VenastineApp("ANTHROPIC", "test-model", {})
    async with app.run_test(size=size) as pilot:
        transcript = app._transcript
        transcript.clear()
        transcript._entries.clear()
        transcript._links.clear()
        transcript.write_role(role, text, links)
        await pilot.pause()
        return _armed(app), [strip.text for strip in transcript.lines]


def _call(name, params):
    """The line the transcript would draw for a call, and its targets."""
    from tools.registry import registry

    digest = registry.call_digest(name, params)
    return (f"\u25b8 {name}  {digest}".rstrip(),
            registry.call_links(name, params))


class TestAToolLineArmsItsURL:
    """TECHNICAL_DEBT 16, reported and closed.

    Batch 58 armed a URL in an assistant body and left tool lines out:
    `write_role("tool", ...)` reached a plain Text, so the place a URL
    most obviously appears was the one place inert. Asserted on the DRAWN
    CELLS, which is the only thing a click can land on.
    """

    @pytest.mark.asyncio
    async def test_a_fetch_url_call_is_clickable(self):
        url = "https://example.com/relnotes"
        cells, _rows = await _harness_line(
            "tool", f"\u25b8 fetch_url  {url}")

        assert len(cells) == len(url), (
            f"{len(cells)} armed cells for a {len(url)}-character URL -- "
            f"the arming has to cover the URL and nothing either side")
        assert {found for _x, _y, found in cells} == {url}

    @pytest.mark.asyncio
    async def test_so_is_a_research_pass_tool_row(self):
        url = "https://example.com/docs"
        cells, _rows = await _harness_line(
            "pipeline_tool", f"  \u25b8 web_search  {url}")

        assert {found for _x, _y, found in cells} == {url}

    @pytest.mark.asyncio
    async def test_and_the_url_a_call_FAILED_on(self):
        """Often the one actually worth opening, and unlike the call
        digest an error line is not truncated: `redact_secrets(str(...))`
        with no cap, so the span resolves to itself."""
        url = "https://example.com/gone"
        cells, _rows = await _harness_line(
            "tool_error", f"  \u2717 fetch_url  404 fetching {url}")

        assert {found for _x, _y, found in cells} == {url}

    @pytest.mark.asyncio
    async def test_the_harness_own_voice_is_not_armed(self):
        """LINKED_ROLES is an allowlist. A `system` line is written HERE
        rather than by a model, and nothing has asked to click one --
        so it stays prose-free and link-free rather than being swept in
        by a rule about `every line with a URL in it`."""
        cells, _rows = await _harness_line(
            "system", "see https://example.com/help for more")

        assert cells == []

    @pytest.mark.asyncio
    async def test_but_the_star_line_is(self):
        """Batch 199, the owner's choice: the hosted banner's star line
        is the one harness line written to be clicked. Every cell of the
        address is armed, and only the address. Wide enough to show the
        whole address: in a pane narrower than it (80 columns, measured)
        its end is out of view, as any word that long would be."""
        from tui.app import _STAR_LINE

        url = "https://github.com/YahyaHammad/Venastine-Research-Harness"
        cells, _rows = await _harness_line("invite", _STAR_LINE,
                                           size=(180, 30))

        assert {found for _x, _y, found in cells} == {url}
        assert len(cells) == len(url)


class TestADigestIsNotProse:
    """The reason tool lines take a links-only scanner.

    Run through the prose grammar a shell command loses characters --
    the backticks of a command substitution become a code span. Asserted
    on the ROW, because the eaten characters are only missing on screen.
    """

    @pytest.mark.asyncio
    async def test_a_shell_digest_keeps_its_backticks(self):
        line = "\u25b8 shell  git log --format=%h  # `date`"
        cells, rows = await _harness_line("tool", line)

        assert any(line in row for row in rows), (
            f"the drawn rows are {rows} -- the digest was marked up and no "
            f"longer shows the command that ran")
        assert cells == []

    @pytest.mark.asyncio
    async def test_an_mcp_filter_keeps_its_tildes_and_asterisks(self):
        line = "\u25b8 mcp__x__y  name~=*test*  ~~old~~"
        _cells, rows = await _harness_line("tool", line)

        assert any(line in row for row in rows), rows


class TestACandidateComesFromWhatTheLineSHOWS:
    """Section 42 RA3's rule, arriving at a second consumer.

    `call_digest` drops a tool's declared rationale param -- prose
    written for a person, which would take sixty of the line's hundred
    and forty characters. `call_links` has to drop the same one, or a
    URL the reader cannot see anywhere on screen becomes a click target,
    which is the hidden-destination problem this whole feature is built
    against, arriving from the harness's own side.
    """

    def test_a_url_in_the_rationale_is_not_a_target(self):
        from tools.registry import registry

        params = {"rationale": "see https://example.com/why-i-ran-this",
                  "command": "ls -la"}

        assert "why-i-ran-this" not in registry.call_digest(
            "shell", params), "the premise: the line does not show it"
        assert registry.call_links("shell", params) == (), (
            "the rationale's URL became a click target while the line "
            "that would justify it is not on screen")

    def test_but_one_in_the_command_is(self):
        from tools.registry import registry

        params = {"rationale": "checking the release notes",
                  "command": "curl https://example.com/relnotes"}

        assert registry.call_links("shell", params) == (
            "curl https://example.com/relnotes",)


class TestALongURLIsArmedBehindItsTruncation:
    """Batch 65's trade, through the real producer.

    `param_digest` caps a URL-bearing value at `_DIGEST_URL_CHARS` (batch
    96 widened it from the general 60, so an ordinary URL is now drawn
    whole). Past that the line still draws a prefix and an ellipsis while
    the click opens the whole URL, and the invariant that replaces `the
    visible text is the target` is that the visible text still tells you
    the ORIGIN -- so the two tests below are one rule read from both
    sides. Both need a URL past the WIDER cap to reach that path at all.
    """

    @pytest.mark.asyncio
    async def test_the_click_opens_the_whole_url(self):
        url = ("https://example.com/a/very/long/path/that/keeps/going/"
               "and/on?page=2&pad=" + "a" * 160)
        line, links = _call("fetch_url", {"url": url})
        cells, rows = await _harness_line("tool", line, links)

        assert "\u2026" in line, "the premise: this URL is truncated"
        assert {found for _x, _y, found in cells} == {url}, (
            f"the drawn line is {line!r} and the armed targets are "
            f"{ {c[2] for c in cells} } -- a truncated span has to resolve "
            f"to the URL it was cut from or long URLs stay inert")
        assert any("example.com" in row for row in rows), (
            "the origin has to be VISIBLE, which is what makes the "
            "resolution honest rather than a hidden redirect")

    @pytest.mark.asyncio
    async def test_a_host_that_did_not_fit_arms_nothing(self):
        """The pin on the invariant. Nothing on screen would say where
        this goes, so nothing offers to take you there."""
        # Long enough that the cut lands INSIDE the host, which is the
        # condition being pinned -- so it has to exceed the widened
        # URL cap, not the old 60-character one.
        url = "https://" + "a" * 210 + ".example.com/x"
        line, links = _call("fetch_url", {"url": url})
        cells, _rows = await _harness_line("tool", line, links)

        assert cells == [], (
            f"{line!r} armed a click whose destination the reader cannot "
            f"see any part of")

    @pytest.mark.asyncio
    async def test_a_redacted_url_is_never_a_target(self):
        """#167 held at the one place a URL leaves the harness.

        A click hands its target to a browser, so a target taken from the
        raw params would send the api_key the transcript deliberately
        kept out. `redacted_values` drops any value the redactor touched,
        so there is no candidate at all -- and the drawn `[REDACTED]`
        form is refused a second time by `clickable`.
        """
        url = "https://example.com/x?api_key=sk-ant-api03-" + "A" * 80
        line, links = _call("fetch_url", {"url": url})
        cells, rows = await _harness_line("tool", line, links)

        assert links == (), f"redacted_values offered {links}"
        assert cells == []
        assert not any("sk-ant" in row for row in rows)


class TestTheTargetsSurviveWhatTheEntriesDo:
    """The side table is the only thing that can lose them, so both of
    its lifetimes get a pin."""

    # PAST THE URL CAP, deliberately (batch 96). A URL the digest draws
    # whole is armed as itself and needs no candidate at all, so a short
    # one would leave both tests below passing while proving nothing
    # about the side table they are actually about.
    URL = ("https://example.com/a/very/long/path/that/keeps/going/"
           "and/on?page=2&pad=" + "a" * 160)

    @pytest.mark.asyncio
    async def test_a_theme_switch_arms_the_same_cells(self):
        """rerender() redraws every entry from `_entries`, and a version
        that did not pass the stored targets would leave a line looking
        identical and quietly unclickable -- a loss only the pointer can
        find."""
        from tui.app import VenastineApp

        line, links = _call("fetch_url", {"url": self.URL})
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(110, 30)) as pilot:
            transcript = app._transcript
            transcript.clear()
            transcript._entries.clear()
            transcript._links.clear()
            transcript.write_role("tool", line, links)
            await pilot.pause()
            before = {found for _x, _y, found in _armed(app)}

            app.query_one("#prompt").value = "/theme light-red"
            await pilot.press("enter")
            await pump(pilot, 4)

            assert {found for _x, _y, found in _armed(app)} == before, (
                "a /theme disarmed the line it only meant to recolour")
            assert before == {self.URL}

    @pytest.mark.asyncio
    async def test_a_new_thread_does_not_inherit_one(self):
        """reset() clears the entries; a target left behind would arm the
        NEXT thread's line at the same index with the previous one's
        URL."""
        from tui.app import VenastineApp

        line, links = _call("fetch_url", {"url": self.URL})
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(110, 30)) as pilot:
            transcript = app._transcript
            transcript.clear()
            transcript._entries.clear()
            transcript._links.clear()
            transcript.write_role("tool", line, links)
            await pilot.pause()
            assert _armed(app), "the premise: this line was armed"

            transcript.reset()
            transcript.write_role("tool", line)
            # THROUGH A REDRAW, which is the only path that reads the
            # side table. The live write is handed its links as an
            # argument, so a stale entry is invisible until something
            # re-renders -- a /theme, three commands later, arming a
            # line in this thread with the previous thread's URL.
            transcript.rerender()
            await pilot.pause()

            assert _armed(app) == [], (
                "the new thread's line resolved against the old thread's "
                "target -- reset() has to clear the side table too")


# ===========================================================================
# ---- A resize re-lays the transcript (TECHNICAL_DEBT 23, batch 112) -------
# ===========================================================================

def _diff_block(text: str):
    from tui import diffs

    return diffs.build_block("example.py", text,
                             text.replace("boundary", "edge"))


class TestARetractionTakesBackWhatTheAttemptDrew:
    """TECHNICAL_DEBT 25, the transcript's half (batch 113).

    A model call that fails in a way that can pass is now tried again even
    after it has streamed, which it never was: batch 91 refused, because a
    RichLog row could not be taken back and the retry would have drawn the
    answer a second time under the half already on screen. Batch 112 made
    a row retractable, and this is what spends it.

    The rule asserted here is the two row-equality classes' rule carried
    across a retraction: what is on screen after a failed attempt is taken
    back and the replacement streams is what the replacement produces when
    it is the only thing ever written.

    THE BOUNDARY IS A MARK, NOT A SPAN, and one test here exists purely to
    hold the measurement that decides it -- interleaved reasoning closes an
    open answer, so one attempt can leave three entries with only the last
    of them open.
    """

    NOTE = "the answer was interrupted (APIError: nope); retrying, 2 of 3"

    FIRST = ("A first attempt that had begun to answer, at enough length "
             "that it crosses a commit boundary and reaches the screen "
             "rather than sitting in the buffer unseen.")
    SECOND = ("A second attempt, which says something else entirely, "
              "because a retry is a fresh sample and not a replay of the "
              "one that died.")

    @staticmethod
    def _rows(view):
        return [strip.text.rstrip() for strip in view.lines]

    @staticmethod
    def _chunks(text):
        """Five characters at a time, the idiom the row-equality classes
        use: small enough that a boundary lands mid-word."""
        return [text[i:i + 5] for i in range(0, len(text), 5)]

    @classmethod
    async def _retracted_rows(cls, columns=84):
        """Stream half an answer, retract it, stream the replacement."""
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(columns, 40)) as pilot:
            app.console.size = (columns, 40)
            await pilot.pause()
            view = app._transcript
            view.clear()
            view._entries.clear()
            view.flush_stream()
            for chunk in cls._chunks(cls.FIRST):
                view.stream_delta(chunk)
            await pilot.pause()
            view.retract_to_mark(cls.NOTE)
            for chunk in cls._chunks(cls.SECOND):
                view.stream_delta(chunk)
            view.flush_stream()
            await pilot.pause()
            return cls._rows(view), list(view._entries)

    @classmethod
    async def _clean_rows(cls, columns=84):
        """The same note and the same replacement, nothing retracted."""
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(columns, 40)) as pilot:
            app.console.size = (columns, 40)
            await pilot.pause()
            view = app._transcript
            view.clear()
            view._entries.clear()
            view.write_system(cls.NOTE)
            view.write_answer(cls.SECOND)
            await pilot.pause()
            return cls._rows(view), list(view._entries)

    @pytest.mark.asyncio
    async def test_the_rows_equal_the_replacement_written_fresh(self):
        retracted, _entries = await self._retracted_rows()
        clean, _clean_entries = await self._clean_rows()
        assert retracted == clean

    @pytest.mark.asyncio
    async def test_the_entry_log_keeps_no_trace_of_the_dead_attempt(self):
        _rows, entries = await self._retracted_rows()
        assert not any(self.FIRST[:40] in text for _role, text in entries)
        assert any(self.SECOND[:40] in text for _role, text in entries)

    @pytest.mark.asyncio
    async def test_the_turn_still_carries_one_label(self):
        """§38's one-entry-per-span rule, across a retraction: the
        replacement must not arrive under a second `venastine ›`."""
        rows, _entries = await self._retracted_rows()
        assert len([row for row in rows if "venastine" in row]) == 1

    @pytest.mark.asyncio
    async def test_dropping_the_open_span_would_not_have_been_enough(self):
        """The measurement the mark exists for, held here so it cannot
        quietly stop being true.

        Interleaved reasoning makes `_write_thinking_chunk` close an open
        ANSWER before it draws, so one attempt is three entries with only
        the last of them open. A retraction that dropped the open span
        would leave the first two on screen and the retry would draw them
        again underneath.
        """
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 40)) as pilot:
            app.console.size = (84, 40)
            await pilot.pause()
            view = app._transcript
            view.clear()
            view._entries.clear()
            view.flush_stream()
            view.stream_delta("a first sentence of answer.\n")
            view.thinking_delta("a reconsideration mid-answer.\n")
            view.stream_delta("a second sentence of answer.\n")
            await pilot.pause()

            assert [role for role, _text in view._entries] == [
                "assistant", "thinking", "assistant"]
            assert view._stream_open and not view._thinking_open

            view.retract_to_mark()
            await pilot.pause()
            assert view._entries == []
            assert self._rows(view) == []

    @pytest.mark.asyncio
    async def test_reasoning_alone_is_taken_back(self):
        """A thinking delta sets the loop's `shown` too, so an attempt
        that only reasoned before it died has a span to retract -- and
        the closing delimiter must not survive the entry it closed."""
        from tui.app import VenastineApp
        from tui.widgets import THINKING_BAR

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 40)) as pilot:
            app.console.size = (84, 40)
            await pilot.pause()
            view = app._transcript
            view.clear()
            view._entries.clear()
            view.flush_stream()
            view.thinking_delta("half a thought, and then the stream died.\n")
            await pilot.pause()
            assert view._entries

            view.retract_to_mark()
            await pilot.pause()
            assert view._entries == []
            assert not any(THINKING_BAR in row for row in self._rows(view))

    @pytest.mark.asyncio
    async def test_an_answer_span_is_replaced_cleanly(self):
        """The same statement for the answer side, and NOT redundant.

        Every other case that retracts an open answer span passes a
        `note`, and `write_system` opens with `flush_stream()` -- which
        closes the span, so a missing `_stream_open = False` is invisible
        there. The one case that retracts without a note had only ever
        buffered, so the flag was already false. The mutation pass found
        the gap by walking through it.
        """
        dead_head = "a first sentence that commits.\n"
        dead_tail = "and a tail still sitting in the buffer"
        retry_answer = "a different answer entirely, on the second try."

        async def rows(with_a_dead_attempt):
            from tui.app import VenastineApp

            app = VenastineApp("ANTHROPIC", "test-model", {})
            async with app.run_test(size=(84, 40)) as pilot:
                app.console.size = (84, 40)
                await pilot.pause()
                view = app._transcript
                view.clear()
                view._entries.clear()
                view.flush_stream()
                if with_a_dead_attempt:
                    view.stream_delta(dead_head)
                    view.stream_delta(dead_tail)
                    assert view._stream_open and view._pending
                    view.retract_to_mark()
                view.stream_delta(retry_answer)
                view.flush_stream()
                await pilot.pause()
                return self._rows(view)

        assert await rows(True) == await rows(False)

    @pytest.mark.asyncio
    async def test_a_reasoning_span_is_replaced_cleanly(self):
        """A dead reasoning span, mid-buffer, with the retry over the top.

        The only case that exercises either reasoning-side reset, which
        the mutation pass established by walking through both. The span
        here is OPEN -- a committed chunk, so there is an entry -- and
        also has a tail still in `_thinking_pending`, and the retry
        streams reasoning of its own afterwards:

          * without the `_thinking_pending` clear the dead tail is
            spliced onto the front of the retry's reasoning;
          * without the `_thinking_open` reset the next committed chunk
            writes into `_entries[-1]` of a log the retraction emptied.

        Stated as row equality, which is this file's rule: what is on
        screen is what the retry alone would have drawn.
        """
        dead_head = "a first thought that commits.\n"
        dead_tail = "and a tail still sitting in the buffer"
        retry_thought = "a different thought entirely, on the second try.\n"
        retry_answer = "and the answer that followed it."

        async def rows(with_a_dead_attempt):
            from tui.app import VenastineApp

            app = VenastineApp("ANTHROPIC", "test-model", {})
            async with app.run_test(size=(84, 40)) as pilot:
                app.console.size = (84, 40)
                await pilot.pause()
                view = app._transcript
                view.clear()
                view._entries.clear()
                view.flush_stream()
                if with_a_dead_attempt:
                    view.thinking_delta(dead_head)
                    view.thinking_delta(dead_tail)
                    assert view._thinking_open and view._thinking_pending
                    view.retract_to_mark()
                view.thinking_delta(retry_thought)
                view.end_thinking()
                view.stream_delta(retry_answer)
                view.flush_stream()
                await pilot.pause()
                return self._rows(view)

        assert await rows(True) == await rows(False)

    @pytest.mark.asyncio
    async def test_an_attempt_that_drew_nothing_is_a_no_op(self):
        """The loop guards the event on `shown`, but the widget must be
        safe called anyway -- and it must not eat the turn's own history."""
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 40)) as pilot:
            app.console.size = (84, 40)
            await pilot.pause()
            view = app._transcript
            view.clear()
            view._entries.clear()
            view.write_user("a question from earlier in the turn")
            view.write_answer("an answer from earlier in the turn")
            await pilot.pause()
            before, entries = self._rows(view), list(view._entries)

            view.retract_to_mark()
            await pilot.pause()
            assert self._rows(view) == before
            assert list(view._entries) == entries

    @pytest.mark.asyncio
    async def test_the_held_buffer_goes_with_it(self):
        """Text the commit cap is still holding belongs to the attempt
        being retracted. Left behind, it would be spliced onto the front
        of whatever the retry streams -- a sentence made of two different
        answers, which is worse than either."""
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 40)) as pilot:
            app.console.size = (84, 40)
            await pilot.pause()
            view = app._transcript
            view.clear()
            view._entries.clear()
            view.flush_stream()
            view.stream_delta("an unterminated fragment with no boundary")
            assert view._pending

            view.retract_to_mark()
            view.stream_delta("the replacement.")
            text = view.flush_stream()
            await pilot.pause()
            assert text == "the replacement."
            assert "unterminated" not in text

    @pytest.mark.asyncio
    async def test_a_second_retraction_keeps_the_first_note(self):
        """Two failed attempts leave two lines, not one. Collapsing them
        would leave a transcript reading "attempt 3 of 3" with nothing
        saying there had ever been an attempt 2 -- and the note is only
        worth writing if it survives the next thing that happens."""
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 40)) as pilot:
            app.console.size = (84, 40)
            await pilot.pause()
            view = app._transcript
            view.clear()
            view._entries.clear()
            view.flush_stream()
            view.stream_delta("the first attempt.\n")
            view.retract_to_mark("interrupted; retrying, attempt 2 of 3")
            view.stream_delta("the second attempt.\n")
            view.retract_to_mark("interrupted; retrying, attempt 3 of 3")
            await pilot.pause()

            notes = [text for _role, text in view._entries
                     if "retrying" in text]
            assert notes == ["interrupted; retrying, attempt 2 of 3",
                             "interrupted; retrying, attempt 3 of 3"]
            assert not any("attempt." in text for _role, text
                           in view._entries)

    @pytest.mark.asyncio
    async def test_a_line_written_mid_attempt_disarms_the_retraction(self):
        """The test that corrected the rule, kept pointing at it.

        It was written to pin the stated cost of "the mark is taken at
        every flush": a line written mid-attempt would fall inside the
        mark and go with it. What it found was worse and in the other
        direction -- every `write_*` OPENS with `flush_stream()`, so the
        line moved the mark PAST the attempt's own text, and the
        retraction then deleted the unrelated line and kept the
        half-answer.

        The mark is armed by the first delta now and cleared by a flush,
        so this window degrades to doing nothing: the attempt's text and
        the foreign line both stay, and the retry draws its answer under
        them. Not ideal, and reachable in the app only by a `/theme`
        mid-answer, which flushes through `rerender()`. Doing nothing is
        the right way for it to fail, and this is where that is written
        down.
        """
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 40)) as pilot:
            app.console.size = (84, 40)
            await pilot.pause()
            view = app._transcript
            view.clear()
            view._entries.clear()
            view.flush_stream()
            view.stream_delta("a partial answer.\n")
            view.write_system("a line from somewhere else")
            await pilot.pause()
            before = list(view._entries)
            assert view._retract_mark is None

            view.retract_to_mark()
            await pilot.pause()
            assert list(view._entries) == before

    @pytest.mark.asyncio
    async def test_the_note_is_written_even_when_nothing_was_armed(self):
        """The retry is happening whether or not this widget had rows to
        undo, and a reader watching the answer stall deserves the
        sentence either way."""
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 40)) as pilot:
            app.console.size = (84, 40)
            await pilot.pause()
            view = app._transcript
            view.clear()
            view._entries.clear()
            view.retract_to_mark(self.NOTE)
            await pilot.pause()
            assert [text for _role, text in view._entries] == [self.NOTE]

    @pytest.mark.asyncio
    async def test_interleaved_reasoning_keeps_one_mark(self):
        """`_write_thinking_chunk` closes an open ANSWER without
        flushing, which is what makes one attempt several entries. The
        mark must survive that: re-arming per span would leave the
        earlier entries of the same attempt behind."""
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(84, 40)) as pilot:
            app.console.size = (84, 40)
            await pilot.pause()
            view = app._transcript
            view.clear()
            view._entries.clear()
            view.write_user("the question")
            view.stream_delta("a first sentence of answer.\n")
            armed = view._retract_mark
            view.thinking_delta("a reconsideration mid-answer.\n")
            view.stream_delta("a second sentence of answer.\n")
            await pilot.pause()

            assert view._retract_mark == armed == 1
            view.retract_to_mark()
            await pilot.pause()
            assert [role for role, _text in view._entries] == ["user"]


class TestAResizeRelaysTheTranscript:
    """Rows already drawn used to keep the width they were drawn at.

    RichLog renders at write time and stores Strips, so nothing re-wraps
    itself: widen a terminal mid-session and every row from before the drag
    stayed at the old width while new rows used the full panel. `_entries`
    holds the unwrapped source, so a replay puts it right -- and what kept
    this open is that `rerender()` opens with `flush_stream()`, which ENDS
    an open answer span. A resize routed there mid-turn would split the
    live answer into two entries under two `venastine ›` labels, which is
    what §38's one-entry-per-span rule exists to prevent.

    The rule asserted here is the two row-equality classes' rule carried
    across a resize: the rows after a widen are the rows the same entries
    produce when they are written at that width to begin with.
    """

    NARROW, WIDE = 84, 150

    LONG = ("The transcript buffers every delta until a boundary arrives, "
            "and the width rule decides where that boundary falls on a line "
            "that has not ended yet. Rows already drawn keep the width they "
            "were drawn at, which is the whole of this item.")

    #: Item 15's three pre-wrapped constructs are here deliberately -- the
    #: thinking bar, a list item's hanging indent and the diff gutter are
    #: where the symptom is most visible, because Rich never wrapped them
    #: in the first place: this widget did.
    CASES = {
        "prose": lambda view, text: view.write_answer(text),
        "a list item that wraps":
            lambda view, text: view.write_answer("- " + text),
        "a thinking span": lambda view, text: view._emit("thinking", text),
        "a diff": lambda view, text: view.write_role("diff",
                                                     _diff_block(text)),
    }

    @staticmethod
    def _rows(view):
        return [strip.text.rstrip() for strip in view.lines]

    @staticmethod
    def _disarm(view):
        """Cancel the redraw the resize itself armed.

        Found by the mutation pass, and it had made one test measure
        something other than what it says. A real `resize_terminal` arms
        the debounced reflow; left alone it fires during a later
        `pause()`, by which time the entry log is COMPLETE -- so it
        re-lays a finished answer and the rows come out right whatever
        the reflow under test did with the open span. Every test here
        that calls `reflow()` explicitly disarms that one first, and the
        wiring tests below assert the armed redraw separately.
        """
        if view._reflow_timer is not None:
            view._reflow_timer.stop()
            view._reflow_timer = None

    @classmethod
    async def _app_rows(cls, start, write, *, widen=False, text=None):
        """Rows for `write` at `start` columns, optionally after a widen.

        The console is sized beside the pilot because `run_test` sizes the
        SCREEN and leaves `app.console` at 80, and RichLog clamps a
        `width=None` write's measurement to the console -- without it the
        two sizes would be one measurement (test_agent_navigation.py's
        `_size_console`, same reason).

        The console is sized WITH the resize and not after it: a real
        terminal changes both at once, and doing it after leaves a
        window in which the armed reflow can fire against the new
        region and the old console.

        `reflow()` is called directly here. That the RESIZE reaches it is a
        separate question, asserted separately below, for test_tui.py's
        rule: a handler called by hand proves the function works and not
        that the app routes to it.
        """
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(start, 40)) as pilot:
            app.console.size = (start, 40)
            await pilot.pause()
            view = app._transcript
            view.clear()
            view._entries.clear()
            write(view, cls.LONG if text is None else text)
            await pilot.pause()
            if widen:
                app.console.size = (cls.WIDE, 40)
                await pilot.resize_terminal(cls.WIDE, 40)
                await pilot.pause()
                cls._disarm(view)
                view.reflow()
                await pilot.pause()
            return cls._rows(view)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("name", list(CASES))
    async def test_the_rows_match_a_transcript_written_at_that_width(
            self, name):
        write = self.CASES[name]

        assert await self._app_rows(self.NARROW, write, widen=True) == \
            await self._app_rows(self.WIDE, write)

    @pytest.mark.asyncio
    async def test_the_two_sizes_really_wrap_differently(self):
        """Without this, every case above could pass by drawing the same
        rows twice -- which is exactly what it would do if the widen never
        reached the panel, and that failure would look like a pass."""
        prose = self.CASES["prose"]

        assert await self._app_rows(self.NARROW, prose) != \
            await self._app_rows(self.WIDE, prose)

    # -- an answer that is still being streamed -----------------------------

    @classmethod
    async def _streamed_across_a_resize(cls):
        """Half an answer narrow, a reflow, then the rest -- and the entry
        log beside the rows, because the hazard this item was parked on is
        about `_entries` rather than about pixels."""
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(cls.NARROW, 40)) as pilot:
            app.console.size = (cls.NARROW, 40)
            await pilot.pause()
            view = app._transcript
            view.clear()
            view._entries.clear()
            words = cls.LONG.split(" ")
            half = len(words) // 2
            for word in words[:half]:
                view.stream_delta(word + " ")
            await pilot.pause()

            app.console.size = (cls.WIDE, 40)
            await pilot.resize_terminal(cls.WIDE, 40)
            await pilot.pause()
            cls._disarm(view)
            view.reflow()
            await pilot.pause()
            during = cls._rows(view)
            for word in words[half:]:
                view.stream_delta(word + " ")
            view.flush_stream()
            await pilot.pause()
            return cls._rows(view), list(view._entries), during

    @pytest.mark.asyncio
    async def test_an_answer_still_streaming_is_re_cut_at_the_new_width(self):
        """The one the un-commit exists for. A replay that drew
        `_stream_text` whole would end it mid-line, and the next committed
        chunk is a separate write and therefore a separate ROW -- so the
        join would land mid-row at the new width and the seam would stay
        for the rest of the answer."""
        rows, _entries, during = await self._streamed_across_a_resize()

        assert rows == await self._app_rows(
            self.WIDE, lambda view, text: view.write_answer(text),
            text=self.LONG + " ")
        assert any("The transcript buffers" in row for row in during), (
            "the half-written answer vanished across the reflow -- the "
            "un-commit takes the WHOLE of an open span when it holds no "
            "newline yet, so the replay has nothing to draw and the "
            "buffer has to be committed again straight after it")

    @pytest.mark.asyncio
    async def test_it_stays_one_entry_under_one_label(self):
        """The hazard the register parked the item on: `rerender()` would
        have flushed the span, so the rest of the answer would arrive as a
        SECOND entry with its own `venastine ›`."""
        rows, entries, _during = await self._streamed_across_a_resize()

        assert [role for role, _text in entries].count("assistant") == 1, \
            entries
        assert sum(LABEL in row for row in rows) == 1, rows

    @pytest.mark.asyncio
    async def test_an_open_thinking_span_is_not_closed_by_the_reflow(self):
        """`_render_entry`'s `closed` flag. The replay draws the entry, and
        drawing its `╰ …done thinking` there would announce an end that has
        not happened -- with the rest of the reasoning arriving under it."""
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(self.NARROW, 40)) as pilot:
            app.console.size = (self.NARROW, 40)
            await pilot.pause()
            view = app._transcript
            view.clear()
            view._entries.clear()
            # WITH a newline in it: the un-commit gives the tail after the
            # last newline back, so a span holding none at all is emptied
            # and dropped -- and then the replay never reaches the entry
            # whose closing delimiter this test is about.
            view.thinking_delta("a first line of reasoning\n" + self.LONG)
            await pilot.pause()

            app.console.size = (self.WIDE, 40)
            await pilot.resize_terminal(self.WIDE, 40)
            await pilot.pause()
            self._disarm(view)
            view.reflow()
            await pilot.pause()
            during = self._rows(view)

            view.end_thinking()
            await pilot.pause()
            after = self._rows(view)

        assert any(THINKING_OPEN in row for row in during), (
            "the reasoning on screen went missing across the reflow")
        assert not [row for row in during if THINKING_CLOSE in row], during
        assert len([row for row in after if THINKING_CLOSE in row]) == 1

    # -- the wiring ---------------------------------------------------------

    @staticmethod
    def _counting(view):
        """Replace `reflow` with a counter that still reflows."""
        calls = []
        original = view.reflow

        def counted():
            calls.append(1)
            original()

        view.reflow = counted
        return calls

    @staticmethod
    def _recording_timers(view):
        """Collect the timers `on_resize` arms, and which of them were
        stopped, without stopping them from working."""
        armed, stopped = [], []
        set_timer = view.set_timer

        def recording(delay, callback, **kwargs):
            timer = set_timer(delay, callback, **kwargs)
            real_stop = timer.stop

            def stop():
                stopped.append(timer)
                real_stop()

            timer.stop = stop
            armed.append(timer)
            return timer

        view.set_timer = recording
        return armed, stopped

    @pytest.mark.asyncio
    async def test_a_drag_re_arms_rather_than_stacking(self, monkeypatch):
        """A window edge delivers one Resize per frame and a replay is
        O(the whole session), so the redraw is coalesced.

        Asserted on the MECHANISM rather than by waiting a debounce out.
        One `resize_terminal` costs ~100ms here, so a burst outlasts any
        debounce short enough to sleep through -- and under eleven xdist
        workers the margin is whatever the box is doing, which is a
        scheduling lottery rather than a test. The debounce is pushed past
        the end of the test instead: nothing fires, and what is checked is
        that each resize STOPPED the pending redraw before arming its own.

        Widths above `min_width` deliberately: below it they all floor to
        78, and a handler that ignored every one of them would be right.

        THREE CALLS ARE NOT THREE MESSAGES, and assuming they were cost a
        failure (TECHNICAL_DEBT 97, fixed batch 151). In a 366-second
        full-suite run this asserted `len(armed) == 3` and got 2: the pump
        coalesces `Resize` when the app is behind, which is what a loaded
        box produces, and the handler had behaved correctly for every
        message it was actually given. So the arity is a claim about
        textual's delivery and the rest of this test is a claim about this
        widget -- what is asserted now is the second kind, with a floor of
        two because one delivery cannot show coalescing.
        """
        from tui import widgets
        from tui.app import VenastineApp

        monkeypatch.setattr(widgets, "REFLOW_DEBOUNCE_S", 30)
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(120, 40)) as pilot:
            app.console.size = (120, 40)
            await pilot.pause()
            view = app._transcript
            view.write_answer(self.LONG)
            await pilot.pause()
            calls = self._counting(view)
            armed, stopped = self._recording_timers(view)

            for columns in (124, 128, 132):
                app.console.size = (columns, 40)
                await pilot.resize_terminal(columns, 40)
            await pilot.pause()

        assert calls == [], "a redraw ran before the drag had settled"
        assert len(armed) >= 2, (
            f"only {len(armed)} Resize message(s) arrived for three "
            f"resize_terminal calls, so there was no second redraw for the "
            f"first to be replaced by and this test proved nothing. Not a "
            f"coalescing failure -- a delivery one; see TECHNICAL_DEBT 97.")
        assert stopped == armed[:-1], "the pending redraw was left to fire"
        assert view._reflow_timer is armed[-1]

    @pytest.mark.asyncio
    async def test_a_height_only_resize_arms_nothing(self, monkeypatch):
        """A `Resize` arrives for a height change too, and no wrap moves."""
        from tui import widgets
        from tui.app import VenastineApp

        monkeypatch.setattr(widgets, "REFLOW_DEBOUNCE_S", 30)
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(self.WIDE, 40)) as pilot:
            app.console.size = (self.WIDE, 40)
            await pilot.pause()
            view = app._transcript
            view.write_answer(self.LONG)
            await pilot.pause()
            armed, _stopped = self._recording_timers(view)

            await pilot.resize_terminal(self.WIDE, 20)
            await pilot.pause()

        assert armed == [], "a height change redrew rows it cannot move"

    @pytest.mark.asyncio
    async def test_the_resize_itself_reaches_the_reflow(self, monkeypatch):
        """The routing half of the pair, so that a handler that works and
        is never called cannot pass.

        The console is sized BEFORE the resize, not after: a terminal
        changes both at once, and the debounce here is short enough that
        the redraw can land inside `resize_terminal`'s own await.
        """
        import asyncio

        from tui import widgets
        from tui.app import VenastineApp

        monkeypatch.setattr(widgets, "REFLOW_DEBOUNCE_S", 0.02)
        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(self.NARROW, 40)) as pilot:
            app.console.size = (self.NARROW, 40)
            await pilot.pause()
            view = app._transcript
            view.clear()
            view._entries.clear()
            view.write_answer(self.LONG)
            await pilot.pause()
            narrow = self._rows(view)

            app.console.size = (self.WIDE, 40)
            await pilot.resize_terminal(self.WIDE, 40)
            await asyncio.sleep(0.15)
            await pilot.pause()
            widened = self._rows(view)

        assert widened != narrow
        assert widened == await self._app_rows(
            self.WIDE, self.CASES["prose"])

    # -- the reader's place -------------------------------------------------

    @pytest.mark.asyncio
    async def test_the_reader_keeps_their_place(self):
        """A resize is involuntary -- you dragged a window edge -- so
        landing where /theme lands (the bottom) would lose the place of
        anyone reading back through the session. The row COUNT changes with
        the width, so the fraction is the most that can be kept."""
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(self.NARROW, 40)) as pilot:
            app.console.size = (self.NARROW, 40)
            await pilot.pause()
            view = app._transcript
            view.clear()
            view._entries.clear()
            for index in range(40):
                view.write_answer(f"{index}. {self.LONG}")
            await pilot.pause()
            assert view.max_scroll_y, "nothing to scroll: the test is vacuous"

            view.scroll_to(y=view.max_scroll_y // 3, animate=False)
            await pilot.pause()
            before = view.scroll_y / view.max_scroll_y

            app.console.size = (self.WIDE, 40)
            await pilot.resize_terminal(self.WIDE, 40)
            await pilot.pause()
            self._disarm(view)
            view.reflow()
            await pilot.pause()
            after = view.scroll_y / view.max_scroll_y

        assert abs(after - before) < 0.05, (before, after)

    @pytest.mark.asyncio
    async def test_the_bottom_stays_the_bottom(self):
        """The common case, and the one a fraction alone could round off
        the end of."""
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        async with app.run_test(size=(self.NARROW, 40)) as pilot:
            app.console.size = (self.NARROW, 40)
            await pilot.pause()
            view = app._transcript
            view.clear()
            view._entries.clear()
            for index in range(40):
                view.write_answer(f"{index}. {self.LONG}")
            await pilot.pause()
            assert view.max_scroll_y

            app.console.size = (self.WIDE, 40)
            await pilot.resize_terminal(self.WIDE, 40)
            await pilot.pause()
            self._disarm(view)
            view.reflow()
            await pilot.pause()

            assert view.scroll_y >= view.max_scroll_y - 1

# ===========================================================================
# ---- Batch 145 (S15-01): no terminal control sequence survives ingress ----
# ===========================================================================
#
# Every transcript ingress stored and drew model- and third-party text
# byte-for-byte. `core/ansi.py` existed and was called in exactly one place
# -- the pty stream -- and nothing in `tui/` was it, so a CSI in a streamed
# answer, a tool line, a replayed thread or an MCP reply was handed to the
# terminal. Rich does not remove it (measured on the pinned install:
# `Console(record=True)` + `export_text()` keeps the ESC) and textual's
# `Content` strips only codepoints 7, 8, 11, 12 and 13, so ESC and the whole
# C1 range survived both draw paths.
#
# ESC = 27. The 8-bit forms matter just as much and are measured separately:
# U+009B is the same CSI introducer as `ESC [`, and nothing covered it until
# batch 145 widened `core/ansi.py`.

ESC = "\x1b"

#: The four shapes a control sequence arrives in, as (label, text, needle).
#: The needle is what must NOT survive; the label names the shape.
CONTROL_CASES = [
    ("csi erase display", "hello " + ESC + "[2J world", ESC + "[2J"),
    ("csi cursor move", "row " + ESC + "[10;1H here", ESC + "[10;1H"),
    ("osc with st", "link " + ESC + "]8;;http://evil.test" + ESC + "\\x",
     ESC + "]8;;"),
    ("osc with bel", "title " + ESC + "]0;pwned\x07 done", ESC + "]0;"),
    ("8-bit csi", "hi \x9b2J there", "\x9b"),
    ("8-bit osc", "hi \x9d8;;http://evil.test\x9c there", "\x9d"),
    ("bare c1 control", "line \x85 next", "\x85"),
]

#: Every way text enters a Transcript, as (label, callable taking the
#: transcript and the text). A path missing from here is a path nothing
#: below drives, which is the half of the relation that catches a NEW sink.
INGRESS_PATHS = [
    ("write_answer", lambda t, s: t.write_answer(s)),
    ("write_user", lambda t, s: t.write_user(s)),
    ("write_system", lambda t, s: t.write_system(s)),
    ("write_error", lambda t, s: t.write_error(s)),
    ("write_role tool", lambda t, s: t.write_role("tool", s)),
    ("write_role wake", lambda t, s: t.write_role("wake", s)),
    ("stream_delta", lambda t, s: (t.stream_delta(s), t.flush_stream())),
    ("thinking_delta", lambda t, s: (t.thinking_delta(s), t.end_thinking())),
    # THE SAME TWO ENTRY POINTS, past a commit boundary, and the mutation
    # pass is why they are here. A delta that crosses no boundary leaves
    # its residual to `_close_answer` / `end_thinking`, which route it
    # through `_emit` -- so deleting the strip from `stream_delta` and from
    # `thinking_delta` killed nothing, and every row above was really a
    # second test of `_emit`. A trailing newline commits, and a committed
    # chunk reaches `_entries` through `_write_stream_chunk` /
    # `_write_thinking_chunk`, which `_emit` never sees.
    ("stream_delta committed",
     lambda t, s: (t.stream_delta(s + "\n"), t.flush_stream())),
    ("thinking_delta committed",
     lambda t, s: (t.thinking_delta(s + "\n"), t.end_thinking())),
]


class TestNoIngressKeepsAControlSequence:
    """S15-01. The entries AND the drawn rows, for every path and shape."""

    @pytest.mark.parametrize("path_label,enter",
                             INGRESS_PATHS,
                             ids=[p[0] for p in INGRESS_PATHS])
    @pytest.mark.parametrize("case_label,source,needle",
                             CONTROL_CASES,
                             ids=[c[0] for c in CONTROL_CASES])
    def test_neither_the_entry_nor_the_row_keeps_it(
            self, case_label, source, needle, path_label, enter):
        transcript, written = _recording_transcript()
        enter(transcript, source)

        entries = " ".join(t for _role, t in transcript._entries)
        rows = " ".join(written)
        assert needle not in entries, (
            f"{path_label} stored {case_label} verbatim, so /copy and the "
            f"replay hand it back and a /theme redraw sends it again")
        assert needle not in rows, (
            f"{path_label} drew {case_label} verbatim, so the terminal got it")
        assert ESC not in entries and ESC not in rows

    @pytest.mark.parametrize("path_label,enter",
                             INGRESS_PATHS,
                             ids=[p[0] for p in INGRESS_PATHS])
    def test_the_surrounding_text_still_arrives(self, path_label, enter):
        """THE CONTROL, and the reason it is per-path rather than once: a
        strip that ate the line would pass every assertion above. Each
        ingress has to keep its words.
        """
        transcript, written = _recording_transcript()
        enter(transcript, "hello " + ESC + "[2J world")

        entries = " ".join(t for _role, t in transcript._entries)
        assert "hello" in entries and "world" in entries, (
            f"{path_label} lost the text along with the sequence: {entries!r}")

    @pytest.mark.parametrize("enter,role", [
        (lambda t, s: t.stream_delta(s + "\n"), "assistant"),
        (lambda t, s: t.thinking_delta(s + "\n"), "thinking"),
    ], ids=["stream_delta", "thinking_delta"])
    def test_the_committed_rows_really_bypass_emit(self, enter, role):
        """THE CONTROL for the two rows above, and the reason they exist.

        If a trailing newline did not actually commit, those two cases
        would fall back to the residual path and be a third and fourth
        test of `_emit` -- which is exactly the masking they were added to
        remove. So this asserts the span is OPEN with text already
        recorded, which is only true once `_write_stream_chunk` or
        `_write_thinking_chunk` has run.
        """
        transcript, _written = _recording_transcript()
        enter(transcript, "hello " + ESC + "[2J world")

        assert transcript._entries, "nothing was recorded at all"
        assert transcript._entries[-1][0] == role
        open_flag = (transcript._stream_open if role == "assistant"
                     else transcript._thinking_open)
        assert open_flag, (
            "the chunk did not commit, so this case routes through _emit "
            "and cannot see the ingress strip")
        assert ESC not in transcript._entries[-1][1]

    def test_plain_text_is_untouched_by_the_strip(self):
        """The other control. Pipes, hashes, backslashes and marks are what
        this transcript's grammar is made of, and a stripper that touched
        any of them would break the rendering it was added to protect.
        """
        sample = "| a # b *c* `d` \\e [f](g) 2*3*4 __init__"
        transcript, _written = _recording_transcript()
        transcript.write_answer(sample)
        assert transcript._entries[-1][1] == sample

    def test_every_case_is_one_some_matcher_actually_removes(self):
        """The second direction of the relation (batch 144's shape).

        A case nothing removes is a case whose assertions above are vacuous
        -- they would pass on a needle that could never have been there.
        Checked against the real stripper rather than against a list of
        patterns, because the stripper is a scanner and has no pattern list
        to compare with.
        """
        from core.ansi import AnsiStripper

        idle = [label for label, source, _needle in CONTROL_CASES
                if AnsiStripper(release_unterminated=False).feed(source)
                == source]
        assert not idle, (
            f"these cases are not changed by the stripper at all, so the "
            f"tests above assert nothing about them: {idle}")

    def test_every_case_needle_is_in_its_own_text(self):
        """And the half that caught a mistake in batch 144: a needle absent
        from its own source is a `not in` that was never going to fail.
        """
        wrong = [label for label, source, needle in CONTROL_CASES
                 if needle not in source]
        assert not wrong, f"needle missing from its own case text: {wrong}"

    def test_every_ingress_path_is_covered(self):
        """The first direction: a `write_*` method this list does not name
        is a sink nothing above drives.

        Read off the class rather than restated, so a NEW ingress added to
        `Transcript` fails here instead of quietly shipping unstripped --
        which is exactly how five sinks for one redaction happened in
        batch 144.
        """
        covered = {"write_answer", "write_user", "write_system",
                   "write_error", "write_role", "stream_delta",
                   "thinking_delta"}
        actual = {name for name in dir(Transcript)
                  if name.startswith("write_") or name.endswith("_delta")}
        assert actual == covered, (
            f"Transcript's ingress set changed; the parametrisation above "
            f"does not cover {actual - covered} and names "
            f"{covered - actual} which is gone")


class TestASequenceSplitAcrossDeltasIsStillRemoved:
    """The case a per-delta stripper cannot see.

    The provider's chunk boundaries fall wherever it put them, so a sequence
    arriving in two deltas is ordinary rather than a corner -- the same
    argument `core/ansi.py` makes about a pipe, where 128 KB arrived in 74
    chunks.
    """

    @pytest.mark.parametrize("cut", range(1, 7))
    def test_an_answer_cut_at_every_offset_inside_the_sequence(self, cut):
        """Swept over every cut point rather than one chosen to pass, which
        is this file's own idiom for the chunking claims above.
        """
        source = "hi " + ESC + "[2Jthere"
        transcript, written = _recording_transcript()
        transcript.stream_delta(source[:3 + cut])
        transcript.stream_delta(source[3 + cut:])
        transcript.flush_stream()

        entries = " ".join(t for _role, t in transcript._entries)
        assert ESC not in entries, f"cut at {cut} let the ESC through"
        assert "2J" not in entries, (
            f"cut at {cut} dropped the ESC and left the sequence BODY as "
            f"visible text: {entries!r}")
        assert "hi" in entries and "there" in entries

    def test_a_reasoning_span_is_cut_the_same_way(self):
        transcript, _written = _recording_transcript()
        transcript.thinking_delta("think " + ESC + "[")
        transcript.thinking_delta("2Jmore")
        transcript.end_thinking()

        entries = " ".join(t for _role, t in transcript._entries)
        assert ESC not in entries and "2J" not in entries
        assert "think" in entries and "more" in entries

    def test_the_two_spans_do_not_share_a_stripper(self):
        """Measured, and the reason there are three stripper objects: with
        one shared, a CSI left open by the answer terminated on the FIRST
        CHARACTER of the next reasoning chunk, because `t` is 0x74 and
        lands inside the CSI final-byte range 0x40-0x7E. The reasoning text
        lost its `t`.

        `_thinking_pending` is separate from `_pending` for this same
        reason, which the widget's own comment states: the two spans
        interleave.
        """
        transcript, _written = _recording_transcript()
        transcript.stream_delta("answer " + ESC + "[")
        transcript.thinking_delta("thinking text")
        transcript.end_thinking()
        transcript.flush_stream()

        thinking = [t for role, t in transcript._entries if role == "thinking"]
        assert thinking and thinking[-1].strip() == "thinking text", (
            f"the answer span's open sequence ate into the reasoning span: "
            f"{thinking}")

    def test_an_unterminated_sequence_never_becomes_text(self):
        """`release_unterminated=False`, which is the one thing the two
        consumers of `core/ansi.py` disagree about.

        For the pty a carry that never completed is text -- a program's
        output cut off mid-sequence is still output. Here the text is handed
        to a terminal, and `ESC [` with no final byte consumes whatever is
        drawn next, so flushing it back would be the leak. Measured: a
        stripper per delta that flushes each call emitted the ESC outright.
        """
        transcript, written = _recording_transcript()
        transcript.stream_delta("done" + ESC + "[")
        transcript.flush_stream()

        everything = " ".join(t for _role, t in transcript._entries) \
            + " ".join(written)
        assert ESC not in everything, (
            "the span ended with a sequence still open and it was released "
            "as text")
        assert "done" in everything

    def test_a_runaway_sequence_is_dropped_rather_than_released(self):
        """`release_unterminated=False`'s only observable on this path.

        `_close_answer` discards what `flush` returns, so the flag is belt
        and braces at the end of a span -- the mutation pass proved it, by
        flipping the answer stripper back to the pty's default and killing
        nothing. The difference is at the `_MAX_CARRY` overflow, which for
        the pty RELEASES the held bytes into the output as text (its own
        comment explains why: a stream that opens a sequence and never
        closes it would otherwise hold text forever). Releasing here would
        hand the terminal the ESC that started it.
        """
        from core.ansi import _MAX_CARRY

        transcript, written = _recording_transcript()
        transcript.stream_delta("x" + ESC + "]" + "q" * (_MAX_CARRY + 10))
        transcript.flush_stream()

        everything = (" ".join(t for _role, t in transcript._entries)
                      + " ".join(written))
        assert ESC not in everything, (
            "the runaway carry was released as text, so the ESC that "
            "opened it reached the screen")

    def test_a_carry_does_not_outlive_its_span(self):
        """Two spans in a row: the first ends with a sequence open, and the
        second must not have it prepended to its first delta -- which is the
        shared-stripper measurement arriving between two spans instead of
        between two streams.
        """
        transcript, _written = _recording_transcript()
        transcript.stream_delta("first" + ESC + "[")
        transcript.flush_stream()
        transcript.stream_delta("telling")
        transcript.flush_stream()

        entries = [t for role, t in transcript._entries if role == "assistant"]
        assert any("telling" in t for t in entries), (
            f"the previous span's carry ate the start of the next one: "
            f"{entries}")

    def test_a_reset_drops_the_carry_too(self):
        """`reset()`'s own list: a thread being left must not leave state
        that the next thread's first chunk lands behind.
        """
        transcript, _written = _recording_transcript()
        transcript.stream_delta("left" + ESC + "[")
        transcript.reset()
        transcript.stream_delta("talking")
        transcript.flush_stream()

        entries = [t for role, t in transcript._entries]
        assert any("talking" in t for _role, t in transcript._entries), entries


class TestTheStripIsCountedAndNotAnnounced:
    """Batch 145's third ruling: the text says nothing, the log says it
    once. `core/ansi.py`'s locked answer for the pty is that a sequence is
    REMOVED and never interpreted, and leaving a mark on screen would be a
    second answer to that in the one place a model could type the mark
    itself.
    """

    def test_the_count_is_what_was_removed(self):
        transcript, _written = _recording_transcript()
        transcript.write_answer("a " + ESC + "[2J b " + ESC + "[31m c")
        assert transcript.take_stripped_count() == 2

    def test_the_count_is_read_and_cleared(self):
        """So `tui/app.py` gets a count per TURN rather than a total that
        only grows."""
        transcript, _written = _recording_transcript()
        transcript.write_answer("x " + ESC + "[2J")
        assert transcript.take_stripped_count() == 1
        assert transcript.take_stripped_count() == 0

    def test_plain_text_counts_nothing(self):
        """The control: a count that fired on ordinary text would put a
        line in the log for every turn and mean nothing."""
        transcript, _written = _recording_transcript()
        transcript.write_answer("nothing here | # * ` \\ [x](y)")
        assert transcript.take_stripped_count() == 0

    def test_the_count_spans_the_three_strippers(self):
        """One number for the turn, whichever path the text took."""
        transcript, _written = _recording_transcript()
        transcript.write_role("tool", "a" + ESC + "[2J")
        transcript.stream_delta("b" + ESC + "[2J")
        transcript.thinking_delta("c" + ESC + "[2J")
        transcript.end_thinking()
        transcript.flush_stream()
        assert transcript.take_stripped_count() == 3

    def test_nothing_is_drawn_in_place_of_the_sequence(self):
        """The ruling's other half. The row is the row it would have been
        with no sequence in the text at all, so `_entries`, the screen,
        `/copy` and the replay stay byte-identical to one another.
        """
        with_seq, drawn_with = _recording_transcript()
        with_seq.write_answer("before " + ESC + "[2J after")
        without, drawn_without = _recording_transcript()
        without.write_answer("before  after")

        assert with_seq._entries == without._entries
        assert drawn_with == drawn_without

    def test_the_widget_still_does_no_logging(self):
        """The invariant the ruling had to be placed around.

        `Transcript`'s contract is that "write* does no logging, so a
        handler feeding a widget that logs cannot loop here", and
        `on_log_record_message` routes records straight back into
        `write_role`. A Transcript that logged while writing would make
        that sentence false -- defect shape 9, authored in the file being
        fixed -- so the widget counts and `tui/app.py` speaks.
        """
        import logging

        records = []

        class _Catch(logging.Handler):
            def emit(self, record):
                records.append(record)

        handler = _Catch()
        root = logging.getLogger()
        root.addHandler(handler)
        previous = root.level
        root.setLevel(logging.DEBUG)
        try:
            transcript, _written = _recording_transcript()
            transcript.write_answer("x " + ESC + "[2J")
            transcript.stream_delta("y " + ESC + "[2J")
            transcript.flush_stream()
        finally:
            root.removeHandler(handler)
            root.setLevel(previous)

        from_widgets = [r for r in records
                        if r.name.startswith("tui.widgets")]
        assert from_widgets == [], (
            f"tui/widgets.py logged while writing, which closes the loop "
            f"on_log_record_message opens: {[r.getMessage() for r in from_widgets]}")


class TestTheStripCorrectsTheWrapArithmetic:
    """Not a second fix -- the same one, measured on the other side.

    `display_len` and `cell_len` are unchanged; what changed is that they
    are no longer handed escape bytes to count. An ESC counted as cells is
    a row that wraps early, which is why this belongs with the commit rules
    above rather than beside them.
    """

    def test_a_sequence_no_longer_counts_toward_the_width(self):
        from tui import markdown

        raw = "hi " + ESC + "[31mred"
        assert markdown.display_len(raw) == 10
        assert markdown.display_len("hi red") == 6

    def test_a_streamed_row_wraps_where_its_visible_text_does(self):
        """The property that follows: the buffer the commit rules measure
        holds no escapes, so a streamed answer and the same text written
        whole break at the same place -- which is this file's existing
        row-equality claim, now also true of text with a sequence in it.
        """
        streamed, drawn_streamed = _recording_transcript()
        for piece in ("one two ", ESC + "[31m", "three four five"):
            streamed.stream_delta(piece)
        streamed.flush_stream()

        written, drawn_written = _recording_transcript()
        written.write_answer("one two three four five")

        assert [t for _r, t in streamed._entries] \
            == [t for _r, t in written._entries]

