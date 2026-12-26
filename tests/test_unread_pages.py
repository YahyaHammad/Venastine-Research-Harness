"""
test_unread_pages.py

ROADMAP_v3 §116 (QA6): while a run reads its sources whole, a finished Pass 1
draft is asked once for the documents it opened and did not read to the end.

THREE THINGS ARE HELD, each where it can go wrong:

  * WHAT IS UNREAD is computed from the pages the thread was really given,
    each made by the tool's own code, so an offset the ask names is one that
    reads what is left.
  * A RUN IS NEVER WORSE OFF FOR THE ASK. The first draft was complete before
    anything was asked, so a second that is unfinished, or came of reading
    nothing, or is a remark about the first, leaves the first standing; and an
    ask that fails costs a trace line, not the run.
  * A RESUME AGREES WITH THE RUN. The draft is read back from the thread,
    where the last reply may be "Nothing more to read.".

The run tests drive the real pipeline with test_trial_arms.py's harness: the
real loop, the real prompts, and only the model and the web scripted.
"""

from types import SimpleNamespace
from uuid import UUID

import pytest

import config
import prompts.system_prompts as system_prompts
from core.client import OUTPUT_CEILING, ModelResponse, StreamToken, ToolCallRequest
from core.reasoning import trial_arms, unread_pages
from core.reasoning.pipeline_storage import load_pipeline_run
from tests.test_trial_arms import (
    _NAMED,
    Model,
    _ran,
    harness,  # noqa: F401 -- the fixture
)
from tools.builtin import fetch_url, read_source

SETTING = "read_whole_sources"
ARM = trial_arms.WITH_WHOLE_SOURCES
PAGE = fetch_url.MAX_CONTENT_CHARS

LONG = "https://example.com/long"
SHORT = "https://example.com/short"
#: Documents by address. LONG is five pages, the last a part of one.
DOCUMENTS = {LONG: "x" * (4 * PAGE + 3000), SHORT: "y" * 900,
             "https://example.com/other": "z" * (2 * PAGE)}

FIRST = "The first draft. " * 40
SECOND = "The second draft, from the whole paper. " * 30
NOTHING = "Nothing more to read."


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(config, "READ_WHOLE_SOURCES", True)


# ===========================================================================
# ---- What the thread was given --------------------------------------------------
# ===========================================================================

def _page(url, body, offset=0):
    return fetch_url._held_page(
        fetch_url._Held(url=url, text=body, start=0, total=len(body),
                        more=False, read_limit=fetch_url.MAX_CONTENT_BYTES),
        offset)


def _served(url, offset=0):
    return _page(url, DOCUMENTS[url], offset)


def _thread(*steps):
    """Stored rows, as archive_history returns them. A step is a reply's
    text, a (tool, result) pair, or the ask."""
    rows = [{"role": "user", "content": "the question"}]
    for n, step in enumerate(steps):
        if step is ASK:
            rows.append({"role": "user", "content": "asked",
                         "harness": {"kind": unread_pages.KIND}})
        elif isinstance(step, str):
            rows.append({"role": "assistant", "text": step, "tool_calls": []})
        else:
            tool, result = step
            rows.append({"role": "assistant", "text": "", "tool_calls": [
                {"id": f"c{n}", "name": tool, "input": {}}]})
            rows.append({"role": "tool", "tool_call_id": f"c{n}",
                         "content": result if isinstance(result, str) else str(result)})
    return rows


ASK = object()


def _read(url, *offsets):
    return [("fetch_url", _served(url, offset)) for offset in offsets]


class TestWhatIsUnread:

    def test_one_page_of_five_leaves_the_other_four(self):
        (document,) = unread_pages.part_read(_thread(*_read(LONG, 0)))
        assert (document.url, document.total) == (LONG, len(DOCUMENTS[LONG]))
        assert document.unread == len(DOCUMENTS[LONG]) - PAGE
        assert document.offsets == [PAGE, 2 * PAGE, 3 * PAGE, 4 * PAGE]

    @pytest.mark.parametrize("steps", [
        _read(SHORT, 0),
        _read(LONG, 0, PAGE, 2 * PAGE, 3 * PAGE, 4 * PAGE),
        _read(LONG, 4 * PAGE, 2 * PAGE, 0, 3 * PAGE, PAGE),
        [],
    ], ids=["one page long", "read through", "read through out of order", "none"])
    def test_a_document_read_to_its_end_is_not_listed(self, steps):
        assert unread_pages.part_read(_thread(*steps)) == []

    def test_what_lies_between_two_pages_is_unread_too(self):
        (document,) = unread_pages.part_read(_thread(*_read(LONG, 0, 3 * PAGE)))
        assert document.gaps == ((PAGE, 3 * PAGE), (4 * PAGE, len(DOCUMENTS[LONG])))
        assert document.offsets == [PAGE, 2 * PAGE, 4 * PAGE]

    def test_pages_that_overlap_are_counted_once(self):
        (document,) = unread_pages.part_read(_thread(*_read(LONG, 0, 5000, 100)))
        assert document.gaps == ((5000 + PAGE, len(DOCUMENTS[LONG])),)

    def test_the_offsets_it_names_read_what_is_left(self, monkeypatch):
        """Held with a page the tool lengthens: a link marker across a page's
        end goes whole onto that page, so pages are not all one length."""
        text = "a" * (PAGE - 2) + "[L1]" + "b" * (3 * PAGE)
        monkeypatch.setitem(DOCUMENTS, LONG, text)
        steps = _read(LONG, 0)
        assert len(steps[0][1]["content"]) > PAGE
        (document,) = unread_pages.part_read(_thread(*steps))
        assert unread_pages.part_read(
            _thread(*steps, *_read(LONG, *document.offsets))) == []

    def test_two_spellings_of_an_address_are_one_document(self):
        again = dict(_served(LONG, PAGE), url=LONG + "#results")
        (document,) = unread_pages.part_read(
            _thread(*_read(LONG, 0), ("fetch_url", again)))
        assert document.offsets[0] == 2 * PAGE and document.url == LONG

    def test_a_paper_s_abstract_page_is_not_the_paper(self):
        """arXiv's two addresses share one key, and one is a page long."""
        abstract = _page("https://arxiv.org/abs/2401.00001", "a" * 900)
        paper = _page("https://arxiv.org/pdf/2401.00001", "p" * 40_000)
        (document,) = unread_pages.part_read(
            _thread(("fetch_url", abstract), ("fetch_url", paper)))
        assert document.url.endswith("pdf/2401.00001")
        assert document.offsets == [PAGE, 2 * PAGE, 3 * PAGE]

    def test_a_file_the_person_supplied_is_a_document_too(self):
        held = SimpleNamespace(supplied={"a.pdf": SimpleNamespace(
            text="s" * (PAGE + 10), total=PAGE + 10)})
        page = read_source.run({"name": "a.pdf"}, parent_run=held)
        (document,) = unread_pages.part_read(_thread(("read_source", page)))
        assert (document.tool, document.url) == ("read_source", "supplied/a.pdf")
        assert document.offsets == [PAGE]
        rest = read_source.run({"name": "a.pdf", "offset": PAGE}, parent_run=held)
        assert unread_pages.part_read(
            _thread(("read_source", page), ("read_source", rest))) == []

    @pytest.mark.parametrize("step", [
        ("fetch_url", {"error": "404"}),
        ("fetch_url", "[SYSTEM: cancelled]"),
        ("fetch_url", "['a', 'list']"),
        ("fetch_url", {"url": LONG, "content": "x", "chars_available": 90_000}),
        ("fetch_url", {"url": LONG, "content": "", "offset": 90_000,
                       "chars_available": 90_000}),
        ("web_search", {"url": LONG, "content": "x", "offset": 0,
                        "chars_available": 90_000}),
    ], ids=["an error", "not a result", "not a dict", "no offset", "no text",
            "another tool"])
    def test_what_is_not_a_page_is_not_a_document(self, step):
        assert unread_pages.part_read(_thread(step)) == []


class TestTheWords:

    def test_each_document_is_named_with_its_tool_and_what_is_left(self):
        said = unread_pages.ask_text(unread_pages.part_read(
            _thread(*_read(LONG, 0), *_read("https://example.com/other", 0))))
        total = len(DOCUMENTS[LONG])
        assert (f"- {LONG} (`fetch_url`): {PAGE:,} of {total:,} characters read. "
                f"Unread from offset {PAGE}, {2 * PAGE}, {3 * PAGE}, {4 * PAGE}.\n"
                f"- https://example.com/other (`fetch_url`): {PAGE:,} of {2 * PAGE:,} "
                f"characters read. Unread from offset {PAGE}.\n") in said
        assert "{documents}" not in said

    def test_a_long_document_s_offsets_are_named_by_where_they_end(self):
        page = _page(LONG, "x" * 200_000)
        said = unread_pages.ask_text(unread_pages.part_read(_thread(("fetch_url", page))))
        (line,) = [each for each in said.splitlines() if each.startswith("- ")]
        first = ", ".join(str(n * PAGE) for n in range(1, unread_pages.OFFSETS_NAMED + 1))
        assert line.endswith(f"Unread from offset {first} and so on to 190000, "
                             f"every {PAGE}, 19 pages in all.")

    def test_the_file_has_one_place_for_the_list_and_says_who_is_asking(self):
        words = system_prompts.SETTING_ASKS[SETTING]
        assert words.count("{documents}") == 1
        assert words.splitlines()[0].startswith("[harness] ")

    def test_the_way_out_it_offers_leaves_the_draft_standing(self):
        """The words to answer with when nothing needs reading are too short
        to be taken for a draft, whatever was read first."""
        assert system_prompts.SETTING_ASKS[SETTING].endswith(f"reply with only: {NOTHING}")
        stands = unread_pages.standing(_thread(FIRST, ASK, *_read(LONG, PAGE), NOTHING))
        assert stands.text == FIRST


# ===========================================================================
# ---- Which draft stands ----------------------------------------------------------
# ===========================================================================

class TestWhichDraftStands:

    def test_a_thread_never_asked_stands_on_its_last_reply(self):
        assert unread_pages.standing(_thread("one", "two")) == unread_pages.Standing("two")
        assert unread_pages.standing([]).text is None

    def test_a_whole_second_draft_that_read_something_replaces_the_first(self):
        stands = unread_pages.standing(
            _thread(*_read(LONG, 0), FIRST, ASK, *_read(LONG, PAGE, 2 * PAGE), SECOND))
        assert stands == unread_pages.Standing(SECOND, True, 2)

    @pytest.mark.parametrize("after, why", [
        ([SECOND], "it read nothing more"),
        ([("fetch_url", {"error": "404"}), SECOND], "it read nothing more"),
        ([*_read(LONG, PAGE), "The draft needs no change."], "was not the whole answer again"),
        ([*_read(LONG, PAGE), "   "], "did not write the answer again"),
        (_read(LONG, PAGE), "did not write the answer again"),
        ([], "did not write the answer again"),
    ], ids=["read nothing", "read only an error", "a remark", "an empty reply",
            "ran out of replies", "no reply"])
    def test_otherwise_the_first_does(self, after, why):
        stands = unread_pages.standing(_thread(*_read(LONG, 0), FIRST, ASK, *after))
        assert (stands.text, stands.asked) == (FIRST, True)
        assert why in stands.why

    def test_a_second_draft_the_ceiling_cut_does_not_replace_a_whole_one(self):
        rows = _thread(FIRST, ASK, *_read(LONG, PAGE), SECOND)
        rows[-1]["finish_reason"] = OUTPUT_CEILING
        stands = unread_pages.standing(rows)
        assert stands.text == FIRST and "output ceiling" in stands.why

    def test_a_second_draft_may_be_shorter_and_still_whole(self):
        shorter = FIRST[:int(len(FIRST) * 0.6)]
        assert unread_pages.standing(
            _thread(FIRST, ASK, *_read(LONG, PAGE), shorter)).text == shorter

    def test_a_reply_that_calls_a_tool_is_not_a_draft(self):
        rows = _thread(FIRST, ASK, *_read(LONG, PAGE), SECOND)
        rows[-1]["tool_calls"] = [{"id": "z", "name": "fetch_url", "input": {}}]
        assert unread_pages.standing(rows).text == FIRST


# ===========================================================================
# ---- In a run --------------------------------------------------------------------
# ===========================================================================

class Cut(str):
    """A reply the output ceiling ended."""


class Reader(Model):
    """test_trial_arms.py's Model, with Pass 1's replies scripted: each is the
    pages to ask for, as (address, offset) pairs, or a text. A pass named in
    `scripts` takes its replies from there; an exception in one is raised."""

    def __init__(self):
        super().__init__()
        self.scripts = {}
        self.sent = []

    def __call__(self, client, provider_name, model, messages, system_prompt,
                 tool_schemas, temperature=None, effort=None):
        named = _NAMED.match(system_prompt)
        self.sent.append((named.group(1), model, messages[-1]))
        script = self.scripts.get(f"{named.group(1)} on {model}",
                                  self.scripts.get(named.group(1)))
        if not script:
            yield from super().__call__(client, provider_name, model, messages,
                                        system_prompt, tool_schemas)
            return
        first = next(m["content"] for m in messages if m.get("role") == "user")
        self.calls.append((named.group(1), first, system_prompt[named.end():]))
        reply = script.pop(0)
        if isinstance(reply, Exception):
            raise reply
        usage = {"input_tokens": 1, "output_tokens": 1}
        if isinstance(reply, str):
            if reply:
                yield StreamToken(text_delta=reply)
            yield StreamToken(final_response=ModelResponse(
                text=str(reply), usage=usage,
                finish_reason=OUTPUT_CEILING if isinstance(reply, Cut) else None))
            return
        yield StreamToken(final_response=ModelResponse(
            text="", usage=usage, tool_calls=[
                ToolCallRequest(id=f"call-{len(self.calls)}-{n}", name="fetch_url",
                                input={"url": url, "offset": offset})
                for n, (url, offset) in enumerate(reply)]))

    def asks(self, during="Pass 1"):
        """What each call of a pass ended on, where the harness was asking."""
        opening = system_prompts.SETTING_ASKS[SETTING].splitlines()[0]
        return [last["content"] for ran, _model, last in self.sent
                if ran == during and last.get("role") == "user"
                and last["content"].startswith(opening)]


@pytest.fixture
def reading(harness, mocker):  # noqa: F811
    """The harness, with the web and Pass 1's replies scripted."""
    model = Reader()
    mocker.patch("core.loop.call_model_stream", side_effect=model)
    mocker.patch("core.loop.registry.dispatch",
                 side_effect=lambda name, params, *a, **k: _served(
                     params["url"], params.get("offset") or 0))
    return SimpleNamespace(drive=harness.drive, model=model)


READS_ON = [[(LONG, 0)], FIRST, [(LONG, PAGE), (LONG, 2 * PAGE)], SECOND]


def _script(reading, *replies, during="Pass 1"):
    reading.model.scripts[during] = list(replies)


def _said(result):
    return [line for line in result.run.trace if line.startswith("Pass 1")]


class TestInARun:

    def test_the_draft_is_asked_once_and_the_second_goes_on(self, reading, on):
        _script(reading, *READS_ON)
        result, _calls = _ran(reading)
        (ask,) = reading.model.asks()
        assert ask == unread_pages.ask_text(
            unread_pages.part_read(_thread(*_read(LONG, 0))))
        assert result.run.raw_response == SECOND
        (claims_from,) = reading.model.inputs("Pass 2")
        assert SECOND in claims_from and FIRST not in claims_from
        assert _said(result)[:2] == [
            "Pass 1: the draft is written, and 1 document it opened was read only in "
            f"part ({len(DOCUMENTS[LONG]) - PAGE:,} characters unread, 4 pages). Asking "
            "once for the pages the answer relies on.",
            "Pass 1: it read 2 more pages and wrote the draft again."]

    def test_it_goes_into_the_draft_s_own_thread_as_the_harness_s(self, reading, on):
        _script(reading, *READS_ON)
        result, _calls = _ran(reading)
        from core.reasoning import resume
        (thread,) = [t["thread_id"] for t in result.run.pass_threads if t["pass"] == "Pass 1"]
        rows = resume.thread_rows(thread)
        (asked,) = [row for row in rows if row.get("harness")]
        assert asked["harness"]["kind"] == unread_pages.KIND
        assert rows[rows.index(asked) - 1]["text"] == FIRST
        assert {call[1] for call in reading.model.calls if call[0] == "Pass 1"} == {
            rows[0]["content"]}

    def test_a_page_the_ask_brought_is_in_the_run_s_corpus(self, reading, on):
        """What Pass 3a checks a quote against. This fake web hands the run no
        whole document, so a page is there only if its result reached it."""
        _script(reading, *READS_ON)
        result, _calls = _ran(reading)
        (held,) = [d for d in result.run.source_documents if d["url"] == LONG]
        assert held["chars"] == 3 * PAGE

    @pytest.mark.parametrize("opened", [[(SHORT, 0)], [(LONG, n * PAGE) for n in range(5)]],
                             ids=["one page long", "read through"])
    def test_a_draft_that_left_nothing_unread_is_not_asked(self, reading, on, opened):
        _script(reading, opened, FIRST)
        result, _calls = _ran(reading)
        assert reading.model.asks() == [] and result.run.raw_response == FIRST
        assert not any("only in part" in line for line in result.run.trace)

    def test_with_the_setting_off_no_draft_is_asked(self, reading):
        _script(reading, *READS_ON[:2])
        result, _calls = _ran(reading)
        assert reading.model.asks() == [] and result.run.raw_response == FIRST

    @pytest.mark.parametrize("setting", [False, True], ids=["off", "on"])
    def test_the_study_s_arm_asks_as_the_setting_does_and_once(
            self, reading, monkeypatch, setting):
        monkeypatch.setattr(config, "READ_WHOLE_SOURCES", True)
        _script(reading, *READS_ON)
        _result, by_setting = _ran(reading)
        (asked,) = reading.model.asks()
        monkeypatch.setattr(config, "READ_WHOLE_SOURCES", setting)
        reading.model.sent.clear()
        _script(reading, *READS_ON)
        result, by_arm = _ran(reading, trial=ARM)
        assert by_arm == by_setting and reading.model.asks() == [asked]
        assert result.run.raw_response == SECOND

    def test_another_arm_does_not_ask(self, reading):
        _script(reading, *READS_ON[:2])
        _ran(reading, trial=trial_arms.WITH_PAGES_AT_ONCE)
        assert reading.model.asks() == []

    def test_no_other_pass_is_asked(self, reading, on):
        _script(reading, [(LONG, 0)], "The report, in prose. " * 20,
                during="Final synthesis")
        result, _calls = _ran(reading)
        assert reading.model.asks("Final synthesis") == []
        assert result.run.final_report.startswith("The report, in prose.")

    @pytest.mark.parametrize("after, line", [
        ([NOTHING], "Pass 1: it read nothing more, so the first draft stands."),
        ([[(LONG, PAGE)], "I read it. No change."],
         "Pass 1: it read 1 more page, but its reply of 21 characters was not the whole "
         f"answer again, which was {len(FIRST.strip())}, so the first draft stands."),
        ([RuntimeError("the provider is down")],
         "Pass 1: reading further failed (RuntimeError: the provider is down), so the "
         "first draft stands."),
        ([[(LONG, PAGE)], RuntimeError("the provider is down")],
         "Pass 1: reading further failed (RuntimeError: the provider is down), so the "
         "first draft stands."),
    ], ids=["nothing to read", "a remark", "the ask fails", "it fails after reading"])
    def test_the_first_draft_survives_the_ask(self, reading, on, after, line):
        _script(reading, [(LONG, 0)], FIRST, *after)
        result, _calls = _ran(reading)
        assert result.run.raw_response == FIRST
        assert FIRST in reading.model.inputs("Pass 2")[0]
        assert line in result.run.trace and len(reading.model.asks()) == 1

    def test_a_draft_the_output_ceiling_cut_is_not_asked(self, reading, on):
        """The whole answer again would be cut in the same place (OC1)."""
        _script(reading, [(LONG, 0)], Cut(FIRST))
        result, _calls = _ran(reading)
        assert reading.model.asks() == [] and result.run.raw_response == FIRST
        assert any("TRUNCATED" in line for line in result.run.trace)

    def test_a_draft_the_spend_cap_stopped_is_not_asked(self, reading, on, mocker):
        """§95: an exhausted turn is not asked. Each reply here is two tokens."""
        mocker.patch("core.config_loader.spend_cap", return_value=4)
        _script(reading, [(LONG, 0)], FIRST)
        result, _calls = _ran(reading)
        assert reading.model.asks() == [] and result.run.raw_response == FIRST
        assert any("token_budget_exceeded" in line for line in result.run.trace)

    def test_one_cut_and_then_corrected_is_judged_by_its_last_reply(self, reading, on):
        """The first attempt finished with no text, and its correction was cut."""
        _script(reading, [(LONG, 0)], "", "", Cut(FIRST))
        result, _calls = _ran(reading)
        assert reading.model.asks() == [] and result.run.raw_response == FIRST

    def test_the_line_is_shown_and_saved_before_the_model_is_asked(self, reading, on):
        """A second draft can take minutes, and a pass must say why."""
        _script(reading, *READS_ON)
        result, _calls = _ran(reading)
        asked = next(i for i, e in enumerate(result.events)
                     if e.kind == "trace_line" and "Asking once" in (e.text or ""))
        read = [i for i, e in enumerate(result.events)
                if e.kind == "tool_call" and e.pass_id == "Pass 1"]
        done = next(i for i, e in enumerate(result.events)
                    if e.kind == "pass_complete" and e.pass_id == "Pass 1")
        assert read[0] < asked < read[1] < done

    def test_what_the_ask_ran_on_a_grant_joins_the_audit_trail(self, reading, on, mocker):
        """§25: one launch-time yes is accounted for by every reply it paid for."""
        from core.reasoning import orchestrator
        recorded = mocker.spy(orchestrator, "_record_granted_calls")
        _script(reading, *READS_ON)
        _ran(reading)
        assert [call.args[1].text for call in recorded.call_args_list
                if call.args[0] == "Pass 1"] == [FIRST, SECOND]

    def test_a_draft_that_was_first_empty_is_asked_when_it_comes(self, reading, on):
        _script(reading, [(LONG, 0)], "", "", FIRST, [(LONG, PAGE)], SECOND)
        result, _calls = _ran(reading)
        assert len(reading.model.asks()) == 1 and result.run.raw_response == SECOND

    def test_each_candidate_is_asked_of_what_it_opened(self, reading, on, monkeypatch):
        monkeypatch.setattr(config, "ENSEMBLE_MODELS", [
            {"provider_name": "TESTV1", "model": "one"},
            {"provider_name": "TESTV1", "model": "two"}])
        reading.model.ensemble = True
        other = "https://example.com/other"
        _script(reading, [(LONG, 0)], FIRST, [(LONG, PAGE)], SECOND, during="Pass 1 on one")
        _script(reading, [(other, 0)], FIRST, NOTHING, during="Pass 1 on two")
        result, _calls = _ran(reading, ensemble_mode=True)
        one, two = reading.model.asks()
        assert LONG in one and other not in one
        assert other in two and LONG not in two
        assert [c["text"] for c in result.run.candidates] == [SECOND, FIRST]


# ===========================================================================
# ---- Resumed ---------------------------------------------------------------------
# ===========================================================================

class TestResumed:

    @pytest.mark.parametrize("after, stands", [
        ([NOTHING], FIRST),
        ([[(LONG, PAGE)], "No change needed."], FIRST),
        ([[(LONG, PAGE)], SECOND], SECOND),
    ], ids=["nothing to read", "a remark", "a second draft"])
    @pytest.mark.parametrize("setting", [True, False], ids=["still on", "since turned off"])
    def test_the_draft_the_run_went_on_with_is_read_back(
            self, reading, on, monkeypatch, after, stands, setting):
        _script(reading, [(LONG, 0)], FIRST, *after)
        reading.model.broken.add("Pass 2")
        failed = reading.drive()
        assert failed.error is not None
        reading.model.broken.clear()
        monkeypatch.setattr(config, "READ_WHOLE_SOURCES", setting)
        resumed, calls = _ran(reading, resume=failed.run_id)
        assert "Pass 1" not in [call[0] for call in calls]
        assert resumed.run.raw_response == stands
        assert stands in reading.model.inputs("Pass 2")[0]

    def _stopped(self, reading, replies, at):
        """A run abandoned in Pass 1 at the first event `at` accepts, as a
        closed shell leaves one."""
        from core.reasoning import orchestrator
        _script(reading, *replies)
        stream = orchestrator.stream_deep_research_pipeline(
            user_query="What does the evidence say about Z?", model="m",
            provider_name="TESTV1")
        run_id = None
        for event in stream:
            if event.kind == "run_started":
                run_id = UUID(event.text)
            if at(event):
                break
        stream.close()
        return run_id

    def test_one_stopped_while_it_read_on_is_not_asked_again(self, reading, on):
        calls = []

        def second_fetch(event):
            if event.kind == "tool_call" and event.pass_id == "Pass 1":
                calls.append(event)
            return len(calls) == 2
        run_id = self._stopped(reading, READS_ON[:3], second_fetch)
        assert len(reading.model.asks()) == 1
        reading.model.sent.clear()
        _script(reading, [(LONG, 3 * PAGE)], SECOND)
        result, _calls = _ran(reading, resume=run_id)
        assert reading.model.asks() == [] and result.run.raw_response == SECOND

    @pytest.mark.parametrize("setting", [True, False], ids=["on", "off"])
    def test_one_stopped_with_its_draft_written_is_asked_only_if_it_reads_whole(
            self, reading, monkeypatch, setting):
        """Drafted with the setting off, so never asked: the attempt that
        carries the draft on decides, by the setting it runs under."""
        run_id = self._stopped(
            reading, READS_ON[:2],
            lambda e: e.kind == "pass_complete" and e.pass_id == "Pass 1")
        monkeypatch.setattr(config, "READ_WHOLE_SOURCES", setting)
        _script(reading, *(READS_ON[2:] if setting else ()))
        result, _calls = _ran(reading, resume=run_id)
        assert len(reading.model.asks()) == setting
        assert result.run.raw_response == (SECOND if setting else FIRST)

    @pytest.mark.parametrize("setting", [True, False], ids=["still on", "since turned off"])
    def test_one_stopped_after_it_declined_keeps_its_first_draft(
            self, reading, on, monkeypatch, setting):
        """The thread's last reply is "Nothing more to read.", and the resume
        hands a stored last reply back as the pass's answer."""
        run_id = self._stopped(
            reading, [[(LONG, 0)], FIRST, NOTHING],
            lambda e: e.kind == "pass_complete" and e.pass_id == "Pass 1")
        monkeypatch.setattr(config, "READ_WHOLE_SOURCES", setting)
        result, calls = _ran(reading, resume=run_id)
        assert "Pass 1" not in [call[0] for call in calls]
        assert result.run.raw_response == FIRST


# ===========================================================================
# ---- What its record says --------------------------------------------------------
# ===========================================================================

class TestTheRecord:

    def test_the_ask_s_words_are_in_the_digest(self, reading, on, monkeypatch):
        def recorded():
            _script(reading, *READS_ON)
            run = _ran(reading)[0]
            return load_pipeline_run(run.run_id)["settings_history"][0]["settings"][SETTING]
        before = recorded()
        arm = trial_arms.settings(trial_arms.BY_ARM[ARM])
        assert before["prompt_sha256"] == arm["prompt_sha256"]
        monkeypatch.setitem(system_prompts.SETTING_ASKS, SETTING, "Other words: {documents}")
        assert recorded() != before
        assert trial_arms.settings(trial_arms.BY_ARM[ARM]) != arm

    def test_a_setting_that_asks_nothing_keeps_its_digest(self):
        for setting, words in system_prompts.SETTING_PROMPTS.items():
            same = trial_arms.digest(words, setting) == trial_arms.digest(words)
            assert same == (setting not in system_prompts.SETTING_ASKS), setting
