"""
core/reasoning/orchestrator.py

Sequences the deep-research pipeline: Pass 0 -> 1 -> 2 -> gate D0 -> (3a -> 3b
for factual claims) -> 3c -> 4 (all claims) -> Pass 5 (code) -> D1 -> the
6a/6b/D2 retry loop -> 6c (template) -> merge -> final synthesis.

SCOPE OF THIS VERSION: core sequential pipeline with optional ensemble
mode (ROADMAP §10: N-candidate Pass 1 generation + a cross-candidate
consistency check, whose contested claims D1 routes to the 6a/6b loop,
ROADMAP_v3 §90). No filesystem output yet
(returns a PipelineRun object; the /output/<run_id>/ file-writing system
is a separate, later piece of work).

ROADMAP §11 (critic-model routing): when a critic pair is configured,
Pass 3a, 3b, and 6c (which re-runs 3a/3b logic) use the critic
provider/model instead of the generator's. Every other pass keeps using
the main provider_name/model. This prevents a model from checking its
own output for errors with the same blind spots. §45 (SQ7) moved WHERE
that pair comes from: core/pipeline_models.resolve("critic") owns the
precedence -- a `/critic` choice in the user-tier store, else
config.CRITIC_MODEL -- so the routing is reachable without editing the
checkout, which for §11's whole life it was not.

ROADMAP §3 (malformed-JSON recovery): JSON-emitting passes are wrapped in
_run_pass_with_json_retry, which on a parse failure re-enters the SAME
pass-thread with a corrective follow-up message -- through the pass's own
entry point since ROADMAP_v3 §99, so a retry streams like the attempt. The failed assistant turn is already in the thread's
history (see _run()'s always-persist fix in core/loop.py), so the model
sees its own prior output in context. Up to config.MAX_JSON_RETRIES
corrective attempts are made; a final ValueError surfaces unrecoverable
failures. ROADMAP_v3 §95 (RO6, amended in batch 267) gives the two prose
passes the same recovery for a reply with no text: _run_pass sends it
through stream_until_text, and a pass still empty fails.

ROADMAP §5 (durable pipeline persistence): each run is wrapped in a
try/except that records status='failed' (with a snapshot of the partial
run) before re-raising, so a mid-pipeline crash still leaves a durable
record. A data-only update_pipeline_run() checkpoint fires after every
run.log() trace line, so even a hard kill (KeyboardInterrupt / SystemExit,
which bypass the except Exception block) leaves the record populated
through the last completed pass. load_pipeline_run() in
pipeline_storage.py provides the read API.

ROADMAP_v2 §22 (pipeline observability): the pipeline is a GENERATOR
yielding PipelineEvents (core/reasoning/events.py), so a shell can render
pass boundaries, trace lines, claim tiers and retries as they happen
rather than waiting for the whole run. Two names:

  stream_deep_research_pipeline()  the generator
  run_pipeline_to_completion()     the drainer, for a caller that wants
                                   only the finished PipelineRun

DECISION P3 IS RETIRED, and it is worth saying why rather than quietly
dropping a name. P3 kept a third, synchronous `run_deep_research_pipeline()`
-- the drainer applied to the generator -- so that "every existing caller:
main.py, tui/app.py and fifteen test sites" would go on working unchanged.
Both shells then left of their own accord: `main.run_research` and
`tui/app.py` iterate the generator so they can render progress, each with a
comment saying it deliberately does not call the wrapper. That left a
public function with no production caller and fifty call sites in tests,
while this docstring went on naming it the live entry point. The
convenience moved to `tests/conftest.run_pipeline`, which is what it had
become; P3's argument was sound and its premise expired.

Decision P2: a pass's own LoopEvents are NOT forwarded up as LoopEvents --
_run_pass TRANSLATES a chosen subset into PipelineEvents (§26 amended this;
§22 had kept a pass fully opaque). It iterates
RunAgentLoop.stream_deep_research_mode() directly. `run_deep_research_mode`,
the synchronous wrapper this line used to name, is gone for
`run_deep_research_pipeline`'s reason and one layer down.
"""

from __future__ import annotations

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from functools import partial

import config
from core import interaction, pipeline_models, second_model, usage_view
from core.client import output_ceiling
from core.config_loader import effective_confidence, effective_source_scoring
from core.loop import MAX_TOKENS_STOP, REFUSED_STOP, RunAgentLoop, refusal_note
from core.reasoning import (
    annotated_draft,
    claim_batches,
    claim_graph,
    knockout,
    lineage,
    run_settings,
    second_passes,
    thin_evidence,
    trial_arms,
    unread_pages,
    wanted_sources,
)
from core.reasoning.base import Claim, PipelineRun, append_section, resolve_by_id
from core.reasoning.confidence_scoring import (
    FLAGGED_TIERS,
    is_contested,
    run_confidence_tiering,
)
from core.reasoning.events import PipelineEvent
from core.reasoning.json_retry import (
    MAX_JSON_RETRIES,
    CutOffAnswer,
    refused,
    stream_until_json,
    stream_until_text,
)
from core.reasoning.json_retry import parse_json_response as _parse_json_response
from core.reasoning.output_writer import write_settings_artifact
from core.reasoning.payload_validation import validate as _validate_payload
from core.reasoning.pipeline_storage import (
    SCOUTED,
    create_pipeline_run,
    reopen_pipeline_run,
    update_pipeline_run,
)
from core.reasoning.pipeline_storage import save_resume_point as _save_resume_point
from core.reasoning.scholar import ScholarLookup
from core.reasoning.source_corpus import SourceCorpus, arxiv_page
from core.reasoning.source_scoring import make_scorer, score_grounding_sources
from prompts import system_prompts
from safety.policy_enforcement import redact_diagnostic_text
from tools.registry import registry

logger = logging.getLogger(__name__)

DEFAULT_PROVIDER = config.DEFAULT_PROVIDER
# FLAGGED_TIERS is confidence_scoring's, imported above (ROADMAP_v3 §105).
MAX_RETRIES = config.MAX_PIPELINE_RETRIES
# The JSON-retry budget lives in core/reasoning/json_retry.py since the
# §20 extraction; a second constant here was a dead knob that invited
# no-op patches (review §19-20 f9).

_CLAIM_INPUT_FIELDS = {"id", "text", "type", "entities", "source_span", "asserted_by_candidates",
                       # ROADMAP_v3 §111 (DG1)
                       "depends_on"}

#: The clock a run's and a pass's wall time is read on (ROADMAP_v3 §108,
#: PW5). Looked up at each read, so a test can move it.
_clock = time.monotonic

#: The review stage's label in the run's totals: the word its own trace
#: lines begin with.
REVIEW_LABEL = "Review"


# ============================================================================
# ---- Small helpers ----------------------------------------------------------
# ============================================================================

class _Progress:
    """The ONE place a trace line becomes durable and becomes an event
    (§22 AC3).

    Before §22 this file paired every `run.log(...)` with an
    `update_pipeline_run(...)` at twenty call sites, and `run.trace` had
    THREE writers: those, review.py's fifteen `run.log()` calls (which
    checkpointed nowhere), and json_retry.py's bare `trace.append()` per
    failed parse. So "§5's persistence fires on every trace line" was
    already untrue, and adding a per-call-site event emission would have
    made it two independent writers of related data -- the bug shape §22
    warns about by name.

    So both are DERIVED from `run.trace` itself. `checkpoint()` emits
    every line appended since it last ran and then persists. Because the
    watermark reads the list rather than the call site, review.py's and
    json_retry.py's lines are picked up too, WITHOUT either module being
    edited or knowing this exists.

    The watermark lives here rather than on PipelineRun because base.py
    is data only and §5 serializes that object -- a field meaningful
    only inside a live generator has no business in a persisted row.
    """

    def __init__(self, run: PipelineRun, emitted: int = 0,
                 usage=None) -> None:
        self.run = run
        # A resumed run starts past the trace it already has (ROADMAP_v3
        # §98): those lines were shown when they happened.
        self._emitted = emitted
        # ROADMAP_v3 §108 (PW5). The run's live tally, None for a caller
        # that keeps none, and the clock its wall time is read from: this
        # process's share, added to what the record already had.
        self.usage = usage
        self._began = _clock()
        # The per-pass figures last announced, so a `usage` event goes out
        # only when a pass has added to them, never for an empty run.
        self._shown: list = []

    def refresh_usage(self) -> None:
        """Put the tally's figures on the run, as they stand now, for the
        next write of the record to store."""
        if self.usage is not None:
            self.run.usage = self.usage.to_dict(
                self.usage.base_seconds + (_clock() - self._began))

    def log_totals(self) -> None:
        """The trace lines a run ends with (§108 PW5): its calls and time,
        then each model's figures."""
        self.refresh_usage()
        for line in usage_view.run_total_lines(self.run.usage):
            self.run.log(line)

    def save_usage(self) -> None:
        """Store the figures of a run a shell abandoned, best-effort: it
        reaches no `except Exception`, and the pass it stopped in had spent
        something. A failure here is logged; the run is ending anyway."""
        try:
            self.refresh_usage()
            update_pipeline_run(self.run.run_id, self.run)
        except Exception:  # noqa: BLE001 -- see the docstring
            logger.warning("Could not store the totals of abandoned run %s.",
                           self.run.run_id, exc_info=True)

    def emit(self):
        """Every un-emitted line, with nothing persisted: for the failure
        path, which has just persisted the run itself."""
        while self._emitted < len(self.run.trace):
            line = self.run.trace[self._emitted]
            self._emitted += 1
            yield PipelineEvent(kind="trace_line", text=line)

    def checkpoint(self, message: str | None = None, done: dict | None = None):
        """Log (optionally), PERSIST, then emit every un-emitted line.

        Persist BEFORE emitting, not after. A generator only advances
        while someone iterates it, so a consumer that abandons the run
        between the yield and the persist would take that checkpoint down
        with it -- §5's durability would silently start depending on a
        UI's willingness to keep reading. This way, a line is already in
        the record by the time anyone is told about it.

        Monotonic: `_emitted` only ever advances, so no line can be
        yielded twice however many times this is called.

        `done` (ROADMAP_v3 §98, RS2) is the resume point of a stage this
        checkpoint ENDS, built by resume.snapshot. Saved after the data, so
        a run killed between the two resumes one stage early rather than
        one stage late. A point that cannot be saved is WARNED and the run
        goes on: it is an aid to a later resume, not the run's record, and
        the cost of losing one is a resume that starts a stage earlier --
        never a reason to fail a run that is working.
        """
        if message is not None:
            self.run.log(message)
        self.refresh_usage()
        update_pipeline_run(self.run.run_id, self.run)
        if done is not None:
            self.save_point(done)
        yield from self.emit()
        # §108 (PW5). After the lines, so a pass's own trace line, which
        # says the same in words, is shown first.
        passes = (self.run.usage or {}).get("passes") or []
        if self.usage is not None and passes != self._shown:
            self._shown = passes
            yield PipelineEvent(kind="usage", usage=self.run.usage)

    def save_point(self, point: dict) -> None:
        """Save a resume point, warning rather than raising (ROADMAP_v3 §98,
        RS2) -- `checkpoint`'s docstring says why a point is not worth a
        working run."""
        try:
            _save_resume_point(self.run.run_id, point)
        except Exception:  # noqa: BLE001 -- see checkpoint's docstring
            logger.warning("Could not save the resume point after %s for "
                           "run %s.", point.get("stage"), self.run.run_id,
                           exc_info=True)

    def recorder(self, pass_id: str, claims=None, halved: bool = False):
        """The `on_thread` a pass is given (ROADMAP_v3 §98, RS3): note the
        pass's thread on the run the moment it exists, and persist it then
        and there. A pass that raises, or a run a quit abandons, would
        otherwise leave a thread its record cannot name -- the abandoned
        case reaches no `except` at all, so nothing later writes it.
        `claims` and `halved` are a batch's (§104, OC11; `_note_thread`)."""
        def record(thread_id) -> None:
            if _note_thread(pass_id, thread_id, self.run.pass_threads,
                            claims=claims, halved=halved):
                update_pipeline_run(self.run.run_id, self.run)
        return record


# One pass_activity event per this many characters streamed. A per-token
# event would be thousands of post_message hand-offs per pass, which is the
# cost Transcript.stream_delta already exists to avoid on the chat path.
_ACTIVITY_CHARS = 2000

# §26's _param_digest, and its two truncation constants, MOVED to
# safety/policy_enforcement.py in §27 -- beside the redactors, because
# §27's replay renderer is its second caller and the redact-before-truncate
# ordering must not exist twice. Imported under its own name rather than
# aliased back to the old private one: an alias would leave two spellings
# for one function, and a reader who greps the old name here should be sent
# to where it now lives, not handed a local rebinding.


class _Counted:
    """One run of one pass, counted toward the run's totals (ROADMAP_v3
    §108, PW5).

    Made as the pass starts, which is when its calls begin to count under
    its label -- every attempt, corrective retry, backstop compaction and
    subagent, since each runs inside it. `settle` ends the count once: it
    adds the run's wall time and writes the pass's trace line, the
    owner's `Pass 2: 1 call, 12s; ...`. A pass driven where no run is
    being tallied counts nothing and writes nothing.

    `stop_clock` is for the review stage, whose consent walk waits on a
    person: its calls still count under the label, its time does not."""

    def __init__(self, label: str) -> None:
        self.label = label
        self._began = _clock()
        self._stopped = None
        self._previous, self._this_run = usage_view.enter_pass(label)
        self._open = True
        self._settled = False

    def stop_clock(self) -> None:
        if self._stopped is None:
            self._stopped = _clock()

    def close(self) -> None:
        """Stop counting under this label; the calls it saw stay counted."""
        if self._open:
            self._open = False
            usage_view.leave(self._previous)

    def settle(self, trace, how: str = "") -> None:
        """Close the count and record it: `how` is "" for a pass that
        finished, else what ended it ("failed", "was stopped")."""
        self.close()
        if self._settled or self._previous is None:
            return
        self._settled = True
        seconds = (self._stopped or _clock()) - self._began
        self._previous[0].ran(self.label, seconds)
        if trace is not None:
            trace.append(usage_view.pass_line(self.label, self._this_run,
                                              seconds, how=how))


class _Streamed:
    """How much one pass has streamed, across ALL its attempts (ROADMAP_v3
    §99, SR5).

    `pass_activity` carries a running total, and `_translate` used to keep
    it in two locals -- right while one call made one attempt. A streamed
    corrective retry is a second `_translate` of the same pass, and a total
    started again from zero would make the panel's figure fall from 48k to
    2k mid-pass: the jump backwards `_translate` already refuses for a
    retraction, for the reason it gives there. So a pass makes one of these
    and hands it to every attempt."""

    def __init__(self) -> None:
        self.chars = 0
        self.announced = 0
        # ROADMAP_v3 §108 (PW1). Thinking, counted as its own figure so
        # `chars` keeps meaning output (O5's concern), with its own mark so
        # a pass that only thinks still announces itself.
        self.thinking = 0
        self.thinking_announced = 0


def _translate(pass_id: str, stream, corpus=None, streamed=None):
    """Turn one pass's LoopEvents into PipelineEvents, and return the
    ModelResponse the pass produced (ROADMAP_v2 §26).

    `streamed` is the pass's `_Streamed` (ROADMAP_v3 §99): one per pass,
    shared by its first attempt and its corrective retries, so the total
    keeps counting. None, the default, is a total of this call alone.

    THE one place a LoopEvent becomes a PipelineEvent. Both _run_pass and
    _run_pass_with_json_retry consume this rather than each iterating the
    stream themselves -- two emission sites for the same translation is how
    they drift, and this file has the twenty-checkpoint version of that
    mistake in its own history (see _Progress).

    What is translated is a SUBSET, chosen for what a person watching a
    ten-pass run needs:

      tool_call / tool_result   the thing §22 P2 made invisible. A pass
                                making fourteen fetch_url calls over
                                several minutes looked exactly like one
                                that had hung.
      pass_activity             for the passes that call no tools at all.
                                Throttled: a total, every _ACTIVITY_CHARS.

    What is NOT translated, and why:

      token_delta text          seven of the ten passes emit raw JSON, so
                                streaming pass output into a transcript
                                buries the report under it. Only the volume
                                escapes, never the content.
      thinking_delta            §38 (O5). Not translated, and since
                                ROADMAP_v3 §108 (PW1) COUNTED, as
                                pass_activity's own `thinking` figure. This
                                said "flip it here if that turns up in a
                                real run", and it did: a researcher's pass
                                thought for minutes and showed nothing.
                                Measured in batch 282, a pass that streamed
                                40,000 characters of thinking and 3,000 of
                                text announced 2,000. Its own figure, not
                                added into `chars`, so `chars` still means
                                output streamed and does not become two
                                instruments, the way batch 27 item 9
                                describes for the token figures.
      retract                   batch 113. A retraction tells a surface
                                that DREW model text to take it back, and
                                this one never drew any -- `chars` is the
                                only thing that escaped. Left monotonic
                                deliberately: the total measures what the
                                pass produced, it is the panel's liveness
                                figure rather than a bill, and a running
                                total that jumped backwards mid-pass
                                would read as the defect instead of the
                                honesty. The TUI's own output-char meter
                                is left alone for the same reason.
      permission_request        §25's ApprovalProvider already carries this
                                to the shell and blocks on the answer. A
                                second rendering of a question already on
                                screen is not observability.
      notice                    a pass's compaction notices, forwarded as
                                trace LINES -- and since §95 its
                                reasoning-only notices, labelled `notice`
                                rather than `compaction` (RO8). M6 makes
                                the compaction ones backstop-only,
                                but "rare" is not "silent" -- §21's rule
                                has no exception for the pipeline, and a
                                backstop fold rewrites what the REST of
                                the pass sees. This used to drop them with
                                the claim that they "already reach the
                                shell as WARNING log records", which was
                                true of blocked and failed compactions and
                                FALSE of successful ones (INFO only --
                                audit #172). A trace line lands in
                                trace.md and both shells print it.

    §45 (SQ2). `corpus` is a SECOND SINK for tool results, not a change to
    what is translated. The rule above -- a successful result body never
    reaches the UI -- is unchanged; this is a different consumer with a
    different need, and the scoring stage cannot check a quote against a
    page nobody kept. None, the default, collects nothing: that is every
    caller that predates §45 and every test double."""
    names: dict = {}          # tool_call id -> name, since tool_result has none
    inputs: dict = {}         # tool_call id -> input, for a failure's URL (§113)
    total = streamed if streamed is not None else _Streamed()
    while True:
        # next() rather than `for event in stream`, because a for loop
        # SWALLOWS the generator's return value -- and the response is
        # returned rather than read off the terminal event precisely
        # because thread_id is attached after the loop finishes. A for
        # loop here would hand every pass a response with no thread_id,
        # and the only symptom would be §3's JSON retry silently starting
        # a new thread instead of correcting the failed one.
        try:
            event = next(stream)
        except StopIteration as stop:
            return stop.value

        if event.token_delta:
            total.chars += len(event.token_delta)
        if event.thinking_delta:
            total.thinking += len(event.thinking_delta)
        if (total.chars - total.announced >= _ACTIVITY_CHARS
                or total.thinking - total.thinking_announced
                >= _ACTIVITY_CHARS):
            total.announced = total.chars
            total.thinking_announced = total.thinking
            yield PipelineEvent(kind="pass_activity", pass_id=pass_id,
                                chars=total.chars, thinking=total.thinking)
        if event.notice:
            # ROADMAP_v3 §95 (RO8). Labelled by what the notice IS: the loop
            # emits a reasoning-only notice inside a pass too, and the trace
            # called every notice a compaction.
            what = ("compaction"
                    if str(event.notice.get("kind", "")).startswith(
                        "compaction") else "notice")
            yield PipelineEvent(
                kind="trace_line",
                text=f"{what} during {pass_id}: {event.notice['text']}")
            if event.notice.get("kind") == second_model.SWITCHED:
                # ROADMAP_v4 §180 (FB8). On the run's record now, so a run
                # that fails later in this pass keeps it.
                check = second_passes.note(pass_id, event.notice["switch"])
                if check:
                    yield PipelineEvent(kind="trace_line", text=check)
        if event.tool_call_start:
            name = event.tool_call_start.get("name")
            names[event.tool_call_start.get("id")] = name
            # §113 (WT1): an error result does not say which URL it was for.
            inputs[event.tool_call_start.get("id")] = (
                event.tool_call_start.get("input"))
            yield PipelineEvent(
                kind="tool_call", pass_id=pass_id, tool=name,
                # §42 (RA3): through the registry, so a tool's
                # declared rationale param is dropped here too -- a
                # pass row is as narrow as a transcript line.
                text=registry.call_digest(
                    name, event.tool_call_start.get("input")))
        if event.tool_result:
            result = event.tool_result.get("result")
            failed = isinstance(result, dict) and "error" in result
            name = names.get(event.tool_result.get("id"))
            params = inputs.get(event.tool_result.get("id"))
            if corpus is not None and not failed:
                # BEFORE the yield, for #42's reason one layer up: a
                # generator only advances while someone iterates it, so
                # collecting after the yield would make the corpus depend
                # on a consumer continuing to read. `corpus.add` ignores
                # every tool it does not recognise.
                corpus.add(name, result)
                corpus.note_obtained(name, params)
                # ROADMAP_v3 §139: a file the run writes is its own, and
                # never evidence for a claim it makes.
                corpus.workspace.note_written(name, params)
            elif corpus is not None:
                # ROADMAP_v3 §113 (WT1). The record of what the run wanted
                # and could not read, for the same reason and at the same
                # moment. Every tool but fetch_url is ignored.
                corpus.note_failure(name, params, result, pass_id)
            yield PipelineEvent(
                kind="tool_result", pass_id=pass_id,
                tool=name,
                ok=not failed,
                # Redacted here too, though dispatch() already ran the
                # result through check_output_policy. One rule owned at one
                # boundary -- "nothing leaves this function unredacted" --
                # beats depending on a guarantee made two layers away that
                # a later refactor could quietly drop.
                text=(redact_diagnostic_text(str(result.get("error")))
                      if failed else None))


def _check_not_truncated(pass_id: str, response, trace: list[str] | None,
                         json_answer: bool = False):
    """A pass that ended on a stop condition did NOT finish; say so.

    `_run_pass` used to return `response.text` and discard `stop_reason`,
    so a pass cut off by the token budget looked exactly like one that
    completed -- and because a budget stop returns the last response AS
    IT STANDS, a pass that was mid-tool-call returned the EMPTY STRING.

    That is not hypothetical. A Pass 1 making 14 tool calls crossed the
    old 250k ceiling, returned "", and the orchestrator stored it as
    raw_response. Pass 2 was then handed "Response to extract claims
    from:\\n" and correctly answered that there was nothing to extract --
    in a shape that is not a claim list -- and the run finally died in
    Claim's constructor, three passes and one confusing TypeError away
    from the thing that actually went wrong.

    TWO outcomes, because truncation is not uniformly fatal:

      * truncated WITH text -- degraded but usable. The pass produced an
        answer and was cut off finishing it; downstream passes can work
        with that. Traced, so the report's own audit log says the answer
        was incomplete, and the run continues.
      * truncated with NO text -- unusable. Everything downstream is
        working from an empty string, and the only question is how many
        passes it takes to produce an incomprehensible error. Raise here,
        naming the pass and the stop reason.

    ROADMAP_v3 §104 (OC1) added a stop with its own wording, `max_tokens`:
    the provider's output ceiling ended the REPLY, which is a different
    ceiling from the two this function used to name, and the one a person
    raises is `max_tokens` in config.yaml. With no text it fails like the
    others. With text, a prose pass is traced and continues, the rule
    above; `json_answer` is a JSON pass, whose cut answer is judged by
    `stream_until_json`, the loop it shares with §20's reviewer: used if
    it still parses and passes its check, failed naming the ceiling if
    not, and never sent the parse corrective.

    ROADMAP_v4 §179 (SF6) added another, `refused`: the provider stopped the
    reply for its content. The same three outcomes, worded for it.
    """
    stop = getattr(response, "stop_reason", None)
    if stop in (None, "complete"):
        return
    text = (getattr(response, "text", "") or "").strip()
    if stop == REFUSED_STOP:
        if not text:
            raise refused(pass_id, response, "it had written no text, so "
                          "every later pass would be working from nothing")
        if json_answer:
            return
        message = (f"{pass_id}: STOPPED (refused) -- its provider stopped the "
                   f"reply for its content before it finished"
                   f"{refusal_note(getattr(response, 'refusal', None))} -- "
                   f"continuing with what it returned.")
        logger.warning("%s", message)
        if trace is not None:
            trace.append(message)
        return
    if stop == MAX_TOKENS_STOP:
        if not text:
            # CutOffAnswer, a ValueError: every caller that fails the pass
            # on one still does, and a batched JSON pass (§104, OC2) can
            # tell this cut from a pass that broke and ask for it in halves.
            raise CutOffAnswer(
                f"{pass_id} ended on 'max_tokens' with no text: its reply "
                f"reached {output_ceiling(getattr(response, 'ceiling', None))}, "
                f"which on some providers bounds "
                f"thinking and text together, so a reply that spent it "
                f"reasoning has nothing to show and every later pass would "
                f"be working from nothing. Raise max_tokens in config.yaml, "
                f"or lower the effort, before resuming.")
        if json_answer:
            return
        message = (f"{pass_id}: TRUNCATED (max_tokens) -- its reply reached "
                   f"{output_ceiling(getattr(response, 'ceiling', None))} "
                   f"before it finished; continuing with "
                   f"what it returned.")
        logger.warning("%s", message)
        if trace is not None:
            trace.append(message)
        return
    # #4: the figures turn a bare reason into a diagnosis. A user who
    # reads token_budget_exceeded as a context problem is repeating the
    # exact misreading item 9 recorded.
    billed = getattr(response, "turn_billed_tokens", None)
    figures = (f" billed {billed:,} this turn"
               if isinstance(billed, int) else "")
    if not text:
        raise ValueError(
            f"{pass_id} ended on {stop!r} with no text{figures}. A stop "
            f"condition returns the last response as it stands, so a pass "
            f"cut off mid-tool-call yields an empty string -- and every "
            f"later pass would be working from nothing. "
            f"(max_steps in config.yaml and a configured settings.json "
            f"max_token_budget spend cap are the two ceilings that "
            f"produce this.)"
        )
    message = (f"{pass_id}: TRUNCATED ({stop}{figures}) -- the pass was cut "
               f"off but produced output; continuing with what it returned.")
    logger.warning("%s", message)
    if trace is not None:
        trace.append(message)


def _ensemble_roster(ensemble_mode: bool) -> list[dict]:
    """The (provider_name, model) pairs Pass 1 runs on, or [] when ensemble
    mode is off. Raises ValueError on a roster that cannot produce a
    meaningful consistency signal (ROADMAP §10 revisit, E1/E5).

    A separate function so every refusal is testable without running a
    pipeline, and so the reasons stay together: this replaces §16's
    sampling-parameter guard, which refused for a mechanism that no longer
    exists.

    Validated by SHAPE only -- provider names and API keys are not checked
    here (E6). §16's /model warns rather than refuses on an empty API_KEY so
    a local OpenAI-compatible endpoint stays usable, and MCP's posture is
    that validation happens by connecting. A candidate whose provider is
    unreachable is named, traced and skipped at run time instead.
    """
    if not ensemble_mode:
        return []

    roster = config.ENSEMBLE_MODELS
    if not roster:
        raise ValueError(
            "Ensemble mode is on but ensemble_models in config.yaml is empty. "
            "Diversity comes from different models now, not from a raised "
            "temperature (ROADMAP §10 revisit), so the roster is required. "
            "Set it in config.yaml to a list of at least two distinct "
            '{"provider_name": ..., "model": ...} entries, or disable '
            "ensemble_mode. There is deliberately no settings.json key for "
            "the roster -- see E2."
        )

    for entry in roster:
        if not isinstance(entry, dict) or not entry.get("provider_name") or not entry.get("model"):
            raise ValueError(
                f"Malformed ensemble_models entry in config.yaml {entry!r}: every "
                f'entry needs both "provider_name" and "model".'
            )

    # DISTINCT pairs, not merely two entries. Repeating one model N times
    # would generate N near-identical candidates -- there is no sampling
    # variation left to make them differ -- and then report maximal
    # cross-candidate consistency for every claim, which Pass 5 reads as
    # confidence. That is precisely the failure §16's guard was added to
    # prevent, and this config is the way to recreate it.
    distinct = {(e["provider_name"], e["model"]) for e in roster}
    if len(distinct) < 2:
        raise ValueError(
            f"Ensemble mode needs at least two DISTINCT models; "
            f"ensemble_models in config.yaml resolves to {len(distinct)} "
            f"({sorted(distinct)}). One model cannot disagree with itself, so "
            f"every claim would score maximal consistency and Pass 5 would "
            f"read that as confidence."
        )
    return list(roster)


def _pass_failed_event(pass_id: str, exc: BaseException) -> PipelineEvent:
    """E14/#115. The one shape a pass failure is reported in: a
    pass_complete carrying ok=False, mirroring tool_result's
    outcome-plus-reason contract. A NEW kind was considered and rejected
    -- tool_result already established payload-carried outcomes in this
    very event set, and a second mechanism for 'ended' would make every
    future consumer learn which applies where. The text is TRUNCATED:
    the trace line (run.log at whatever site caught this) carries the
    full cause, and an event payload is not the place to duplicate it
    unboundedly."""
    return PipelineEvent(
        kind="pass_complete", pass_id=pass_id, ok=False,
        text=f"{type(exc).__name__}: {exc}"[:200])


def _pass_kwargs(on_thread, resume_thread) -> dict:
    """The two §98 arguments a pass forwards to the loop, only when set, so
    a pass that is neither recorded early nor resumed calls
    `stream_deep_research_mode` exactly as it did before §98."""
    kwargs = {}
    if on_thread is not None:
        kwargs["on_thread"] = on_thread
    if resume_thread is not None:
        kwargs["resume_thread"] = resume_thread
    return kwargs


#: ROADMAP_v3 §104 (OC6). What a resumed pass whose stored answer was cut is
#: asked, once. Not the parse corrective: that tells a model its JSON is
#: malformed, and this answer was not malformed but unfinished.
CUT_ANSWER_ASK = (
    "Your last answer was cut off by the output token limit before it "
    "finished, so none of it can be used. Give your complete answer again, "
    "from the beginning, in the form the task asks for.")


#: ROADMAP_v4 §179 (SF6). The same, for a stored answer the provider stopped
#: for its content. A resume is a person's decision, and may be on another
#: model, so the pass is asked for its answer once more.
REFUSED_ANSWER_ASK = (
    "Your last answer was stopped by the provider before it finished, so "
    "none of it can be used. Give your complete answer again, from the "
    "beginning, in the form the task asks for.")


def _resumed_attempt(pass_id: str, thread_id, model: str, provider_name: str,
                     temperature, authorization, effort, activity, corpus,
                     trace, on_thread, streamed=None):
    """The first attempt of a pass a resume hands its old thread (ROADMAP_v3
    §98, RS4). Returns the response to carry on with, or None when the
    thread cannot be continued and the pass must start again.

    FOUR OUTCOMES, by what the thread's last row is (resume.thread_tail):

      an answer   the response the pass returned before the run died. It is
                  handed back AS the first attempt, with no model call, so
                  everything after it -- the truncation check, the JSON
                  re-check and its corrective retries, the apply -- runs on
                  it exactly as it ran the first time. The run that
                  prompted §98 failed on an answer the parser now accepts
                  (RS7), so its Pass 3a resumes with no call at all.
      a cut one   an answer the output ceiling ended (ROADMAP_v3 §104,
                  OC6). Handed back, it would be sent the parse corrective
                  OC1 rules out, so the pass is asked ONCE in the same
                  thread, which keeps every tool result it gathered, for
                  the whole answer at the ceiling now configured. A reply
                  cut again fails as the first one did.
      a stopped   an answer the provider stopped for its content (ROADMAP_v4
      one         §179, SF6). The same single ask, in its own words.
      a request   the run stopped before the model replied. The loop
                  resends it in the same thread, which keeps every tool
                  result the pass had gathered.
      nothing     the thread is gone. The pass starts again.
    """
    from core.client import ModelResponse
    from core.reasoning import resume as resume_module

    kind, text = resume_module.thread_tail(thread_id)
    if kind == "answer":
        if trace is not None:
            trace.append(f"{pass_id}: resumed from the answer stored in its "
                         f"thread; no model call.")
        response = ModelResponse(text=text, usage={})
        response.thread_id = thread_id
        return response
    if kind in ("cut", "refused"):
        if trace is not None and kind == "refused":
            trace.append(f"{pass_id}: resumed in its own thread; the answer "
                         f"stored there was stopped by its provider, so the "
                         f"pass is asked once for the whole answer.")
        elif trace is not None:
            trace.append(f"{pass_id}: resumed in its own thread; the answer "
                         f"stored there was cut off at the output ceiling, "
                         f"so the pass is asked once for the whole answer, "
                         f"at {output_ceiling()}.")
        return (yield from _translate(pass_id, RunAgentLoop.stream_deep_research_mode(
            pass_input=None, model=model, pass_id=pass_id,
            provider_name=provider_name, temperature=temperature,
            authorization=authorization, effort=effort, activity=activity,
            follow_up=(CUT_ANSWER_ASK if kind == "cut"
                       else REFUSED_ANSWER_ASK),
            **_pass_kwargs(on_thread, thread_id),
        ), corpus=corpus, streamed=streamed))
    if kind == "pending":
        if trace is not None:
            trace.append(f"{pass_id}: resumed in its own thread, resending "
                         f"the request the run stopped on.")
        return (yield from _translate(pass_id, RunAgentLoop.stream_deep_research_mode(
            pass_input=None, model=model, pass_id=pass_id,
            provider_name=provider_name, temperature=temperature,
            authorization=authorization, effort=effort, activity=activity,
            **_pass_kwargs(on_thread, thread_id),
        ), corpus=corpus, streamed=streamed))
    if trace is not None:
        trace.append(f"{pass_id}: its thread could not be read back; "
                     f"starting the pass again.")
    return None


def _corrections(pass_id: str, thread_id, model: str, provider_name: str,
                 temperature, authorization, effort, activity, corpus,
                 streamed, on_thread):
    """The turn a pass's corrective retries go through (ROADMAP_v3 §99,
    SR1): each corrective is sent into the pass's own thread through the
    pass's own entry point, and translated like the attempt it corrects.

    So a retry is the same pass continuing in every respect the attempt
    had -- its span (the panel row stays), its prompt, backstop compaction,
    its tool calls on screen, its fetched pages in the corpus (SR4) and its
    output added to the same running total (SR5). Before §99 a retry went
    through `continue_conversation`, which drains its own loop, and the
    owner's Pass 6b spent 25 minutes and 14 model calls correcting one
    answer with nothing on screen. `json_retry` holds the loop; this is
    only its route into the model."""
    def turn(message: str, record: dict | None = None):
        # §116 (QA6): `record` marks the row as the harness's own.
        marked = {} if record is None else {"follow_up_record": record}
        return _translate(pass_id, RunAgentLoop.stream_deep_research_mode(
            pass_input=None, model=model, pass_id=pass_id,
            provider_name=provider_name, temperature=temperature,
            authorization=authorization, effort=effort, activity=activity,
            follow_up=message, **marked, **_pass_kwargs(on_thread, thread_id),
        ), corpus=corpus, streamed=streamed)
    return turn


def _read_further(pass_id: str, text: str, thread_id, turn, ask: bool,
                  authorization, trace: list[str] | None, checkpoint):
    """ROADMAP_v3 §116 (QA6). A finished draft's one ask to read what it left
    unread, RETURNING the draft the pass stands on.

    `text` is the answer the pass has, and a run is never worse off for the
    ask: a second draft that was not finished, or came of reading nothing, or
    is only a word about the first, leaves the first standing, and an ask
    that fails is a trace line and not a failed pass. unread_pages.standing
    decides, from the thread, which is what a resume decides from.

    `ask` is whether the run reads its sources whole and the draft finished.
    Without it this still settles a thread an earlier attempt of the run
    asked."""
    from core.reasoning import resume as resume_module

    rows = resume_module.thread_rows(thread_id)
    stands = unread_pages.standing(rows)
    documents = unread_pages.part_read(rows) if ask and not stands.asked else []
    if not stands.asked and not documents:
        return text

    def say(line: str):
        if trace is not None:
            trace.append(line)

    if documents:
        say(unread_pages.asked_line(pass_id, documents))
        if checkpoint is not None:
            yield from checkpoint()
        try:
            response = yield from turn(unread_pages.ask_text(documents),
                                       {"kind": unread_pages.KIND})
        except Exception as exc:  # noqa: BLE001 -- the draft is already whole
            logger.warning("%s: reading further failed", pass_id, exc_info=True)
            say(f"{pass_id}: reading further failed ({type(exc).__name__}: "
                f"{exc}), so the first draft stands.")
            return text
        _record_granted_calls(pass_id, response, authorization)
        stands = unread_pages.standing(resume_module.thread_rows(thread_id))
    say(unread_pages.settled_line(pass_id, stands))
    return stands.text or text


def _run_pass(pass_id: str, pass_input: str, model: str, provider_name: str,
              temperature: float | None = None, authorization=None,
              trace: list[str] | None = None, pass_threads: list | None = None,
              effort: str | None = None, corpus=None, activity=None,
              on_thread=None, resume_thread=None, checkpoint=None,
              finish_reading: bool = False):
    """One LLM-backed pass. Every actual model call in this file goes
    through this single function.

    §22: a GENERATOR that yields the pass boundary and returns the
    response text (`text = yield from _run_pass(...)`). The pass id is
    named once here rather than restated beside twelve call sites.

    §26: the pass is now ITERATED rather than called, through _translate,
    so what it does between its start and its end is visible. Same shape
    as §22's own change to the shells -- the drainer still exists and is
    still what every other caller uses.

    Batch 25 (#139): effort reaches the passes like authorization does --
    threaded from the shell's setting through the pipeline, validated per
    RECEIVING model by effort_for() inside the loop, so an ensemble roster
    or critic routing needs no effort-specific handling here.

    ROADMAP_v3 §95, amended in batch 267: every caller of this function is
    a PROSE pass (Pass 1, each ensemble candidate, Final synthesis), and a
    prose pass that comes back with no text is now asked again in its own
    thread (stream_until_text, the JSON passes' recovery and budget) and
    FAILS if it is still empty. Before, a model that replied with
    reasoning only twice ended the pass `complete` with "", and the run
    finished with an empty raw response and an empty report.

    The retries stream like the JSON passes' since ROADMAP_v3 §99 (SR2):
    see `_run_pass_with_json_retry`, which says what that changes.

    ROADMAP_v3 §98: `on_thread` records the pass's thread as it opens
    (RS3), and `resume_thread` is a failed pass's thread for a resume to
    continue (RS4, `_resumed_attempt`). A resumed answer goes through the
    same text retry as a fresh one.

    ROADMAP_v3 §116 (QA6): with `finish_reading` a finished answer is asked
    once for the documents it opened and did not read to the end
    (`_read_further`). Pass 1's, while the run reads its sources whole.
    """
    yield PipelineEvent(kind="pass_start", pass_id=pass_id)
    streamed = _Streamed()
    # ROADMAP_v3 §108 (PW5). Settled in each of the three ways a pass ends:
    # finished, failed, or closed with the run a shell abandoned.
    counted = _Counted(pass_id)
    try:
        response = None
        if resume_thread is not None:
            response = yield from _resumed_attempt(
                pass_id, resume_thread, model, provider_name, temperature,
                authorization, effort, activity, corpus, trace, on_thread,
                streamed=streamed)
        if response is None:
            response = yield from _translate(pass_id, RunAgentLoop.stream_deep_research_mode(
                pass_input=pass_input, model=model, pass_id=pass_id, provider_name=provider_name,
                temperature=temperature, authorization=authorization, effort=effort,
                activity=activity, **_pass_kwargs(on_thread, None),
            ), corpus=corpus, streamed=streamed)
        _record_granted_calls(pass_id, response, authorization)
        _record_pass_thread(pass_id, response, pass_threads)
        _check_not_truncated(pass_id, response, trace)
        # The pass's own entry point, so a retry runs under the prompt
        # the attempt ran under: a retry that saw a different tool set
        # than the attempt it corrects is a different pass.
        turn = _corrections(
            pass_id, response.thread_id, model, provider_name,
            temperature, authorization, effort, activity, corpus,
            streamed, on_thread)
        ended = response

        def settle(reply):
            nonlocal ended
            _settle_text_retry(pass_id, reply, authorization, trace)
            ended = reply

        text = yield from stream_until_text(
            response,
            label=pass_id,
            turn=turn,
            trace=trace,
            on_response=settle,
            announce=checkpoint,
        )
        if finish_reading or resume_thread is not None:
            # A draft something stopped is not asked, by §95's rule for the
            # spend cap and §104's (OC1) for the output ceiling: the one has
            # nothing left to spend, and the other would be cut again.
            finished = getattr(ended, "stop_reason", None) in (None, "complete")
            text = yield from _read_further(
                pass_id, text, response.thread_id, turn,
                finish_reading and finished, authorization, trace, checkpoint)
        counted.settle(trace)
    except Exception as exc:
        # E14/#115, UNIFORM: a fatal pass reports itself before its
        # exception propagates, so no shell is left holding a row that
        # only ever says "running" -- the same property the ensemble
        # skip path needs, reached from the one site both share.
        counted.settle(trace, "failed")
        yield _pass_failed_event(pass_id, exc)
        raise
    finally:
        counted.settle(trace, "was stopped")
    yield PipelineEvent(kind="pass_complete", pass_id=pass_id, ok=True)
    return text


def _settle_text_retry(pass_id: str, response, authorization,
                       trace: list[str] | None) -> None:
    """Batch 267. What `_run_pass` does to its first attempt, done to each
    corrective one: its granted calls join the §25 audit trail (a retry is
    the same pass continuing), and its stop reason is read by the same
    rule. A retry cut off by a ceiling with no text FAILS here, naming the
    stop -- asking again into an exhausted turn says the same thing at a
    cost, and "the last reply was empty" would hide which ceiling it hit.
    One cut off WITH text is traced as truncated and used, like the
    attempt it corrects."""
    _record_granted_calls(pass_id, response, authorization)
    _check_not_truncated(pass_id, response, trace)


def _record_pass_thread(pass_id: str, response, pass_threads) -> None:
    """Note which thread this pass ran in (§27 T2 / AC6).

    BEFORE _check_not_truncated, which can raise: the thread of a pass that
    died mid-tool-call is the single most useful one to be able to open, and
    recording after the check would lose exactly that one.

    `pass_threads` IS `run.pass_threads`, shared by reference for the same
    reason §25's granted_calls is: one object means the record is already on
    the run at every §5 checkpoint and on the failure path, rather than
    being assembled at the end by a run that reached the end.

    A separate optional argument rather than a `run` parameter, because
    `trace` beside it is a list too and _run_pass_with_json_retry takes it
    positionally in twelve call sites -- swapping both for the run object is
    a bigger change than §27 asked for. Default None keeps every test double
    that calls these two functions working.
    """
    if pass_threads is None:
        return
    _note_thread(pass_id, getattr(response, "thread_id", None), pass_threads)


def _note_thread(pass_id: str, thread_id, pass_threads, claims=None,
                 halved: bool = False) -> bool:
    """Add one pass thread to the run's list, once. Returns whether it was
    new. Since ROADMAP_v3 §98 (RS3) a pass reports its thread when it
    STARTS and again when it returns, and a resumed pass reports the thread
    it continues, so the second report of an id must not be a second
    entry: §27 promises one entry per pass however many corrections it
    took.

    ROADMAP_v3 §104 (OC11): a pass that takes its claims in batches has a
    thread per batch, and each entry names the claims its thread was asked
    about (`claims`), and whether it is half of a cut batch (`halved`). A
    resume continues a failed batch in its own thread with exactly those
    claims, whatever the batches would be cut as now. A pass that asked
    about every claim at once records neither, as before."""
    if pass_threads is None or thread_id is None:
        return False
    key = str(thread_id)
    if any(isinstance(e, dict) and e.get("thread_id") == key
           for e in pass_threads):
        return False
    entry = {"pass": pass_id, "thread_id": key}
    if claims is not None:
        entry["claims"] = list(claims)
    if halved:
        entry["halved"] = True
    pass_threads.append(entry)
    return True


def _record_granted_calls(pass_id: str, response, authorization) -> None:
    """Note calls that ran on a pre-flight grant (§25 audit trail).

    Authorization moved up-front, so accountability moves after: this is
    the record of what one launch-time yes actually authorised, for a run
    nobody was watching.

    Accumulated ON THE AUTHORIZATION BUNDLE rather than in module state or
    a thirteenth argument. The bundle is already shared by reference across
    every pass -- that is how GrantBudget counts one ceiling rather than
    ten -- and what the authorization was spent on is authorization state.
    A module global would also break the moment two pipelines ran.
    """
    if authorization is None:
        return
    for call in getattr(response, "granted_calls", ()) or ():
        authorization.granted_calls.append({"pass": pass_id, **call})


def _run_pass_with_json_retry(
    pass_id: str,
    pass_input: str,
    model: str,
    provider_name: str,
    trace: list[str] | None = None,
    temperature: float | None = None,
    authorization=None,
    pass_threads: list | None = None,
    claim_ids: list | None = None,
    ensemble: bool = False,
    effort: str | None = None,
    corpus=None,
    activity=None,
    on_thread=None,
    resume_thread=None,
    checkpoint=None,
    cut_is_handled: bool = False,
):
    """Runs one JSON-emitting pass and recovers from malformed JSON.

    The recovery itself lives in core/reasoning/json_retry.py, shared with
    §20's reviewer. All this function adds is the pass's own first attempt
    and the two pass-specific facts the shared loop cannot know: which
    system prompt to continue under, and that a retry's tool calls belong
    on the same §25 audit trail as the original attempt's.

    ROADMAP §3: attempts = max_retries + 1 (1 initial +
    config.MAX_JSON_RETRIES corrective, per core/reasoning/json_retry.py).
    Unrecoverable failure raises ValueError with the final parse error
    attached; the caller's try/except turns that into a durable
    status='failed' record.

    §30 (B3): the payload spec is bound HERE, from the pass id, rather
    than passed in by each of the eight call sites. A call site that
    forgot the argument would be silently unvalidated, which is the exact
    condition this batch exists to remove -- and payload_validation.validate
    raises on a pass id it has no spec for, so an eleventh JSON-emitting
    pass cannot arrive by omission.

    This function still returns TEXT, deliberately, even though it now
    parses the payload internally to check it. Around twenty test sites
    patch or drain it and assert on the returned string, and §20's
    reviewer shares the retry loop's contract; re-parsing a short string
    is cheaper than moving twenty seams in the batch that adds the check.

    `claim_ids` is the set the APPLY step will resolve against -- the
    factual claims for 3a/3b (batch 220), every claim for 4, the
    currently-flagged batch for 6a/6b -- because
    validating against a wider set would accept an entry that then lands
    on nothing.

    §22: a generator, like _run_pass, and for the same reason. The
    corrective attempts need no event kind of their own -- json_retry.py
    appends a trace line per failed parse, which _Progress's watermark
    carries to the consumer. pass_complete fires after the retries
    resolve, so a pass is not reported finished while it is still arguing
    with the model about JSON.

    ROADMAP_v3 §99 lifted the limit §26 stated here: the FIRST attempt was
    translated and the retries were not, because they reached the model
    through continue_conversation(), which drains its own loop. The owner's
    Pass 6b then spent 25 minutes and 14 model calls correcting one answer
    with its tool count frozen and its panel row gone, and looked hung. A
    retry now goes through `_corrections`, the pass's own entry point, so
    it streams like the attempt (SR1). `checkpoint` is the run's
    `_Progress.checkpoint`: called the moment a parse fails, it saves the
    trace line and shows it, so the retry's tool calls appear under the
    reason for them rather than 25 minutes before it (SR3). None, for a
    caller with no run, leaves the line to the next checkpoint as before.

    §45's limit went with §26's: a page a corrective retry fetches reaches
    the corpus like the attempt's (SR4), so a source cited from one is
    scored against its text rather than falling back to
    `similarity_method: "llm"`.

    ROADMAP_v3 §98: `on_thread` and `resume_thread` as for `_run_pass`. A
    resumed answer goes through the same retry loop as a fresh one, so the
    re-check with no model call and the corrective retries after it are
    this function's existing path rather than a second one.

    `cut_is_handled` (ROADMAP_v3 §104, OC2) is a batched pass that will ask
    for a cut batch again as two halves. Its CutOffAnswer still propagates,
    and the pass's usage line says it was cut off, but no `pass_failed` is
    emitted: the pass has not failed, and the halves start at once.
    """
    yield PipelineEvent(kind="pass_start", pass_id=pass_id)
    streamed = _Streamed()
    # ROADMAP_v3 §108 (PW5), as in `_run_pass`.
    counted = _Counted(pass_id)
    try:
        response = None
        if resume_thread is not None:
            response = yield from _resumed_attempt(
                pass_id, resume_thread, model, provider_name, temperature,
                authorization, effort, activity, corpus, trace, on_thread,
                streamed=streamed)
        if response is None:
            response = yield from _translate(pass_id, RunAgentLoop.stream_deep_research_mode(
                pass_input=pass_input, model=model, pass_id=pass_id, provider_name=provider_name,
                temperature=temperature, authorization=authorization, effort=effort,
                activity=activity, **_pass_kwargs(on_thread, None),
            ), corpus=corpus, streamed=streamed)
        _record_granted_calls(pass_id, response, authorization)
        # §27: the retries re-enter THIS thread (`_corrections`), so one
        # entry per pass is the whole truth however many corrections it took.
        _record_pass_thread(pass_id, response, pass_threads)
        # BEFORE the retry loop. A truncated pass returned no JSON because it
        # was cut off, not because the model wrote malformed JSON -- sending
        # a "your last response did not parse" nudge into a thread that has
        # already exhausted its budget spends more of it to be told the same
        # thing, and reports a parse failure for something that never parsed
        # because it was never finished.
        _check_not_truncated(pass_id, response, trace, json_answer=True)

        text = yield from stream_until_json(
            response,
            label=pass_id,
            # The pass's own entry point (SR1), which builds pass_prompt()
            # from the same AUTHORIZATION as the attempt did -- #68: a retry
            # carrying different catalogs silently sees a different tool set
            # than the attempt it corrects. It also carries §47's sink
            # (batch 75's hop), the configured spend cap with no separate
            # pass ceiling (#4), and the pass's thread.
            turn=_corrections(
                pass_id, response.thread_id, model, provider_name,
                temperature, authorization, effort, activity, corpus,
                streamed, on_thread),
            trace=trace,
            on_response=lambda r: _record_granted_calls(pass_id, r, authorization),
            validate=lambda payload: _validate_payload(
                pass_id, payload, claim_ids=claim_ids, ensemble=ensemble),
            announce=checkpoint,
        )
        counted.settle(trace)
    except Exception as exc:
        if cut_is_handled and isinstance(exc, CutOffAnswer):
            counted.settle(trace, "was cut off")
            raise
        # E14/#115: same uniform failure report as _run_pass -- a JSON
        # pass that exhausts its retries is a pass that ended badly,
        # whatever the exception class.
        counted.settle(trace, "failed")
        yield _pass_failed_event(pass_id, exc)
        raise
    finally:
        counted.settle(trace, "was stopped")
    yield PipelineEvent(kind="pass_complete", pass_id=pass_id, ok=True)
    return text


def _claim_from_json(raw: dict) -> Claim:
    """Filters to known input fields so an unexpected extra key from the
    model doesn't crash claim construction; required fields (id/text/type)
    still raise if genuinely missing."""
    filtered = {k: v for k, v in raw.items() if k in _CLAIM_INPUT_FIELDS}
    return Claim(**filtered)


# ROADMAP_v2 §30 (B5). THE THREE _apply_* FUNCTIONS RETURN WHAT THEY
# APPLIED, and their checkpoint lines interpolate that rather than the
# count the pass was ASKED about.
#
# `Pass 3a: grounded {len(unique_entities)} unique entities across
# {len(factual_claims)} factual claim(s).` is emitted verbatim whether
# every entry landed or none did -- it is built entirely from this side of
# the call. Driven with 3a/3b answering about ids Pass 2 never issued, the
# run reported grounding 4 entities across 3 claims while grounding
# nothing, then spent four more model calls in the 6a/6c loop and reported
# that nothing could be verified. base.py:87 calls the trace "at least as
# trustworthy an artifact as the final report itself"; a line derived from
# its own input cannot be.
#
# A count of CLAIMS TOUCHED, not entries consumed: a pass that answers
# twice about one claim has affected one claim, and the reader is deciding
# whether the pass did its job.


def _apply_grounding(claims: list[Claim], grounding_entries: list[dict]) -> int:
    by_id = resolve_by_id(claims)
    applied = set()
    for entry in grounding_entries:
        claim = by_id.get(entry.get("claim_id"))
        if claim:
            claim.grounding_sources = entry.get("sources", [])
            claim.grounding_status = entry.get("status")
            applied.add(claim.id)
    return len(applied)


def _ground_and_score(run: PipelineRun, grounding_entries: list[dict], corpus,
                      scorer=None, knobs=None, scholar=None,
                      claims=None) -> int:
    """Apply Pass 3a/6b's grounding, then everything §45 derives from it.

    THE ONE SEAM BOTH GROUNDING SITES GO THROUGH. There are two -- Pass 3a
    and Pass 6b's re-validation -- and §45 adds work that has to happen at
    both: a source scored only on the run's first grounding would carry a
    stale number after a revision changed the claim it was scored against.
    Deriving beside each call instead is the shape the "fix at the
    producer" rule exists to prevent, and a third caller could then arrive
    without it.

    Returns what `_apply_grounding` returned, so the checkpoint lines that
    interpolate it keep reporting what was APPLIED rather than what the
    pass was asked about (§30, B5).

    `run.source_documents` is refreshed HERE, and this is its only writer.
    Late enough to include everything grounding retrieved, and early
    enough that a run dying in a later pass still carries the evidence it
    had already gathered -- the failure path being where an unattended
    run's record matters most.

    `claims` NARROWS BOTH HALVES, and defaults to the whole run. Pass 3a
    passes the factual claims since batch 220 (#247), the only ones it is
    shown: the default let an entry naming a speculative claim mark it
    grounded. §66 (A26) passes the 6a/6b loop's current batch, and it has to
    reach the SCORING as well as the apply: `score_grounding_sources`
    "rewrite[s] EVERY claim's grounding_sources with computed scores" by
    default, so a 6b round recomputed the sources of claims D1 had already
    finished with, while the re-tiering beside it was deliberately scoped
    to the batch. Driven with the corpus grown by that round -- which is
    what a grounding round does -- a claim the payload never named had its
    `quote_verified` rewritten from None to True. That one moves no score
    by design (§45 slice A), but the embedding and scholar phases run over
    the same set and do move one, and the claim they would move is not
    re-tiered.

    A PARAMETER THAT EXISTED AND WAS NEVER PASSED. `score_grounding_sources`
    has had `claims` since §45; the one production caller omitted it, so
    the narrowing it was built for was available and unused.
    """
    targets = run.claims if claims is None else claims
    applied = _apply_grounding(targets, grounding_entries)
    _collect_sources(run, corpus)
    knobs = knobs or {}
    score_grounding_sources(
        run, claims=claims, corpus=corpus, scorer=scorer, scholar=scholar,
        overrides=knobs.get("domain_overrides"),
        **{k: knobs[k] for k in ("window_chars", "max_windows",
                                 "claim_min_chars",
                                 "authority_adjustment_cap") if k in knobs})
    return applied


def _workspace_started_at(point) -> float:
    """When the run began, for its workspace files (ROADMAP_v3 §139): a file
    changed after this is the run's own. A resumed run began when its first
    attempt did, so what that attempt wrote is still its own."""
    if point is not None and point.started_at is not None:
        return point.started_at
    return time.time()


def _collect_sources(run: PipelineRun, corpus) -> None:
    """THE writer of `run.source_documents`: the evidence the run gathered,
    as the corpus holds it now.

    Two callers. `_ground_and_score`, as before, for both grounding sites.
    And a resumed run that is past Pass 3a (ROADMAP_v3 §98, RS6): the field
    is in-memory only, so a resume starts without it, and its corpus has
    just been rebuilt from the stored tool results -- without this its
    artifacts would list no sources unless a 6b round happened to run. It
    is the same call both times, which is what keeps "one writer" true."""
    if corpus is not None:
        run.source_documents = corpus.artifact_entries()


def _sources_were_scored(run: PipelineRun) -> bool:
    """Whether §45's scoring stage ran for this run.

    Pass 5 needs this because an empty source list is AMBIGUOUS on its own
    -- "the model claimed grounded and cited nothing" on a scored run,
    "this claim was built without a scoring stage" everywhere else -- and
    only the first should cost a claim its grounding weight.

    Derived from the run rather than tracked in a flag, so it cannot go
    stale: the stage runs exactly when Pass 3a produced grounding, which
    is exactly when some factual claim carries a status.
    """
    return any(c.grounding_status is not None for c in run.claims)


def _apply_critic(claims: list[Claim], critic_entries: list[dict]) -> int:
    by_id = resolve_by_id(claims)
    applied = set()
    for entry in critic_entries:
        claim = by_id.get(entry.get("claim_id"))
        if claim:
            claim.fallacies = entry.get("fallacies", [])
            claim.contradictions = entry.get("contradictions", [])
            claim.critic_severity = entry.get("severity", 0.0)
            applied.add(claim.id)
    return len(applied)


def _note_entries_outside_the_batch(run: PipelineRun, batch: list[Claim],
                                   *entry_lists, pass_id: str, scope: str,
                                   asked: str, why: str) -> int:
    """Say that a pass answered about a claim it was not asked about.

    §66 (A26). The apply is scoped to the batch, so such an entry lands on
    nothing -- and `review.py` settled the policy for exactly this shape:
    a finding it cannot apply is DROPPED AND TRACED, because dropping in
    silence is indistinguishable from applying. 6b's own checkpoint line
    reports how many claims came out clean, which is an effect and
    therefore cannot report this.

    FOUR PASSES SINCE BATCH 220. 6a made the same
    drop twenty lines above 6b and said nothing (#248), and 3a and 3b,
    shown only the factual claims, applied to every claim (#247): a 3a
    entry could mark a speculative claim grounded, which gate D0 says cannot
    happen, and a 3b severity on one moved its tier -- measured, MEDIUM to
    LOW at 0.5 and to UNVERIFIED at 0.8, which then cost it 6a/6b rounds.
    Each caller says its own `scope`, what it `asked` about and `why` an
    answer outside it must not land.

    The id cross-check does not cover it and is not meant to: B5 makes a
    TOTAL mismatch the error and a partial one deliberately not, since a
    model that gets nine of ten right must not cost a run nine passes.
    Measured -- a payload naming the batch PLUS one extra id passes
    `claim_ids=[c.id for c in flagged]` unchanged, which is why the apply
    is where this had to be fixed and the trace is what makes the drop
    visible.
    """
    known = {c.id for c in batch}
    outside = sorted({entry.get("claim_id") for entries in entry_lists
                      for entry in entries if isinstance(entry, dict)}
                     - known - {None})
    if outside:
        run.log(
            f"{pass_id}: {len(outside)} claim id(s) in the response name a "
            f"claim outside {scope} "
            f"({', '.join(repr(i) for i in outside[:3])}) -- dropped. "
            f"{pass_id.removeprefix('Pass ')} was asked about {len(known)} "
            f"{asked}; {why}"
        )
    return len(outside)


def _apply_assumption_flags(claims: list[Claim], assumptions: dict) -> int:
    by_id = resolve_by_id(claims)
    applied = set()
    for claim_id, flags in assumptions.get("per_claim_flags", {}).items():
        claim = by_id.get(claim_id)
        if claim:
            claim.assumption_flags = flags
            applied.add(claim.id)
    return len(applied)


def _synthesis_input(run: PipelineRun, directives: list | None = None) -> str:
    """What final synthesis reads.

    A FUNCTION, not a string built once. §20 re-runs synthesis after a
    correction is accepted, and reusing the string built before the review
    would regenerate the report from the UNCORRECTED claims -- producing a
    report that changed for no reason while the correction silently went
    nowhere.
    """
    text = (
        f"Original query:\n{run.user_query}\n\n"
        f"Final annotated claims:\n{json.dumps([vars(c) for c in run.claims])}\n\n"
        f"Coverage gaps:\n{json.dumps(run.coverage_gaps)}"
    )
    if directives:
        text += (
            "\n\nA reviewer raised the following about the previous draft of "
            "this report, and a human approved each one. Address them:\n"
            + "\n".join(f"- {d}" for d in directives)
        )
    return text


def _with_block(run: PipelineRun, pass_id: str, text: str, make, what: str,
                why_none: str = "") -> str:
    """`pass_id`'s input with the block a setting gives it at its end, and the
    trace line saying so. `make` returns (the block, what the trace says of
    it), and `why_none` is added when there is no block.

    At the END because that is where the setting's words in the pass's prompt
    say to look. A block that cannot be made costs the run that block and
    nothing else (#81's rule): the pass does its work without it, as it does
    with the setting off."""
    try:
        block, said = make()
    except Exception as e:
        logger.warning("The %s was skipped (it could not be made): %s",
                       what, e, exc_info=True)
        block, said = "", f"was given no {what}, because it could not be made"
    run.log(f"{pass_id} {said}{'' if block else why_none}.")
    return f"{text}\n\n{block}" if block else text


def _with_outline(run: PipelineRun, text: str, outlined: bool) -> str:
    """Final synthesis's input, with the draft's outline while
    `synthesis_outline` is on (ROADMAP_v3 §110, AD3 and AD4)."""
    if not outlined:
        return text
    return _with_block(run, "Final synthesis", text,
                       lambda: annotated_draft.outline_input(run), "outline")


# ===========================================================================
# ---- ROADMAP_v3 §113: the sources the run could not read -------------------
# ===========================================================================

def _asked(run: PipelineRun, point: str):
    """The record of the question at `point`, or None: each point asks once,
    and a resumed run reads the record from its resume point."""
    for entry in run.source_asks:
        if isinstance(entry, dict) and entry.get("point") == point:
            return entry
    return None


def _not_asked_because(ask, unattended: bool, folder) -> str | None:
    if unattended:
        return "the run is unattended"
    if ask is None:
        return "nobody can be asked"
    if folder is None:
        return "the supplied/ folder could not be made"
    return None


def _ask_about_sources(point: str, run: PipelineRun, corpus, ask,
                       unattended: bool, authorization, folder, progress,
                       scouted: bool = False):
    """Put the sources the run could not read to the user, at `point`, once
    (WT5). A generator returning (authorization, pending): `pending` is the
    text the redraft or the re-grounding is given, "" when the answer
    brought nothing it could use.

    `authorization` comes back because a run with none is given one the
    moment a file is supplied: read_source reaches the files through it,
    and every pass after this one is handed this same object.

    `scouted` is a scout's resume (WT2): there the files in the folder are
    the answer the scout asked for, so with nobody to ask they are read
    anyway, and read even when the draft wanted nothing."""
    if _asked(run, point) is not None:
        return authorization, ""
    sources = wanted_sources.listed(
        wanted_sources.entries(corpus, run.claims), point)
    reads_anyway = scouted and folder is not None
    if not sources and not reads_anyway:
        return authorization, ""
    entry = {"point": point, "listed": len(sources)}
    # The claims that cite what is listed, kept as asked: the answer can
    # make those sources readable (a fetch that answers now, a file matched
    # to its address), and they are the claims to ground again.
    citing = sorted({c for s in sources for c in s.get("cited_by") or ()})
    if citing:
        entry["citing"] = citing
    why = _not_asked_because(ask, unattended, folder)
    if why is not None and not reads_anyway:
        entry.update(asked=False, why=why)
        run.source_asks.append(entry)
        yield from progress.checkpoint(
            f"{point}: {len(sources)} source(s) could not be read; not asked, "
            f"because {why}.")
        return authorization, ""

    if why is not None or not sources:
        choice, note = interaction.SOURCES_SUPPLIED, ""
        entry.update(asked=False, why=why or "the draft wanted nothing",
                     answer=choice)
        yield from progress.checkpoint(
            f"{point}: {len(sources)} source(s) could not be read; not asked, "
            f"because {why or 'the draft wanted nothing'}, so the scout's "
            f"supplied/ folder is read as the answer.")
    else:
        yield from progress.checkpoint(
            f"{point}: {len(sources)} source(s) could not be read; asking "
            f"what to do about them.")
        payload = wanted_sources.question(sources, point, folder)
        payload["choices"] = list(interaction.SOURCES_CHOICES)
        payload["options"] = [interaction.SOURCES_LABELS[choice]
                              for choice in interaction.SOURCES_CHOICES]
        payload["wait_s"] = config.WANTED_SOURCES_WAIT_S
        choice, note = interaction.ask(ask, interaction.Request(
            kind=interaction.SOURCES, payload=payload))
        entry.update(asked=True, answer=choice, note=note)

    supplied, obtained = [], []
    if choice != interaction.SOURCES_PROCEED:
        # The folder is read on EVERY answer but "proceed": a user who saved
        # a file and then typed a note instead of choosing has supplied it.
        held = authorization.supplied if authorization is not None else {}
        supplied, skipped = wanted_sources.load_supplied(folder, held)
        # WT8: which address each file stands for, among those listed.
        matched, ambiguous = wanted_sources.match(supplied, sources)
        if supplied:
            if authorization is None:
                from core.approval import RunAuthorization
                authorization = RunAuthorization()
            for document in supplied:
                document.url = matched.get(document.name)
                authorization.supplied[document.name] = document
                corpus.add_supplied(document.name, document.text,
                                    url=document.url,
                                    whole=wanted_sources.held_whole(document))
        entry["supplied"] = [d.artifact() for d in supplied]
        if ambiguous:
            entry["ambiguous"] = [{"name": name, "urls": urls}
                                  for name, urls in ambiguous.items()]
        if skipped:
            entry["skipped"] = skipped
        if choice == interaction.SOURCES_RETRY:
            obtained = _retry_fetches(sources, corpus, point)
            entry["retried"] = len(sources)
            entry["obtained"] = obtained
    pending = wanted_sources.pending_note(
        supplied, obtained,
        note if choice != interaction.SOURCES_PROCEED else "")
    entry["pending"] = pending
    run.source_asks.append(entry)
    if pending:
        yield from progress.checkpoint(
            f"{point}: the answer brought {len(supplied)} supplied file(s) and "
            f"{len(obtained)} source(s) that answer now"
            + ("; with a note" if note else "") + ".")
    else:
        yield from progress.checkpoint(
            f"{point}: " + ("proceeding without them, as answered."
                            if choice == interaction.SOURCES_PROCEED
                            else "the answer brought nothing new; proceeding "
                                 "without them."))
    return authorization, pending


def _retry_fetches(sources, corpus, point: str) -> list:
    """Fetch every listed source again, in code (WT5's "I've connected
    access"). Through the registry, so the URL policy, the output policy and
    the network meter apply exactly as to the model's own calls. Returns
    the URLs that answer now.

    `wanted_sources_retry_parallel` at a time (WT9): 111 URLs one at a
    time, each allowed `fetch_url`'s timeout, was minutes after the answer.
    The fetches run in threads, each in a copy of this context, and their
    results are recorded HERE, in the listed order, because the corpus is
    not shared between threads and the record must read the same on every
    run. A refusal by policy (`ToolCallDenied`) ends the recording at that
    URL, as it ended the loop before: a policy refuses the tool, not one
    address, so the rest were refused too.

    ROADMAP_v3 §106 (SO1): each fetch hands its whole text to the corpus
    from inside fetch_url, under the corpus's lock, as a pass's fetch does;
    what is recorded here, in order, is the page and the outcome.

    An arXiv paper cited by its abstract page is fetched as its PDF (SO9):
    the abstract page answering again would obtain nothing."""
    from tools.context import RunInfo
    from tools.registry import ToolCallDenied, registry

    urls = [s.get("url") for s in sources]
    urls = [u for u in urls
            if isinstance(u, str) and u.startswith(("http://", "https://"))]
    if not urls:
        return []

    targets = [(url, corpus.retry_url(url)) for url in urls]

    def fetch(target):
        try:
            return registry.dispatch("fetch_url", {"url": target},
                                     parent_run=holder), None
        except ToolCallDenied as denied:
            return None, denied
        except Exception as exc:  # noqa: BLE001 -- one URL must not stop the rest
            return {"error": f"Could not fetch URL: {exc}"}, None

    # The run's corpus and nothing else: a retry is the harness's own fetch,
    # with no model to inherit. These are sources the run could NOT read, so
    # it holds no copy of them to serve instead.
    holder = RunInfo(model="", provider_name="", corpus=corpus)
    width = min(len(targets), config.WANTED_SOURCES_RETRY_PARALLEL)
    with ThreadPoolExecutor(max_workers=width,
                            thread_name_prefix="venastine-retry") as pool:
        futures = [pool.submit(copy_context().run, fetch, target)
                   for _, target in targets]
        outcomes = [future.result() for future in futures]

    obtained = []
    for (url, target), (result, denied) in zip(targets, outcomes):
        if denied is not None:
            logger.info("Not retrying %s: %s", url, denied)
            break
        params = {"url": target}
        if isinstance(result, dict) and "error" not in result:
            corpus.add("fetch_url", result)
            answered = result.get("url")
            if not (isinstance(answered, str)
                    and arxiv_page(answered).startswith("abs")):
                corpus.note_obtained("fetch_url", params)
            if corpus.reading(url) == "full":
                obtained.append(url)
        else:
            corpus.note_failure("fetch_url", params, result,
                                f"{point} retry")
    return obtained


def _restore_supplied(run: PipelineRun, corpus, authorization,
                      folder_of=None):
    """A resumed run's supplied files, read again from the folder of run
    `folder_of`: its own when not given, and for a branch the parent's, which
    is where they were put. The ones its answers recorded, unchanged since
    (by sha256). Returns the authorization, made if the run had none."""
    wanted, stands_for = {}, {}
    for entry in run.source_asks:
        records = entry.get("supplied") if isinstance(entry, dict) else None
        for record in records or ():
            if isinstance(record, dict) and record.get("name"):
                wanted[record["name"]] = record.get("sha256")
                stands_for[record["name"]] = record.get("stands_for")
    if not wanted:
        return authorization
    found, _skipped = wanted_sources.load_supplied(
        wanted_sources.folder(folder_of or run.run_id), {})
    kept = [d for d in found if wanted.get(d.name) == d.sha256]
    if kept:
        if authorization is None:
            from core.approval import RunAuthorization
            authorization = RunAuthorization()
        for document in kept:
            document.url = stands_for.get(document.name)
            authorization.supplied[document.name] = document
            corpus.add_supplied(document.name, document.text,
                                url=document.url,
                                whole=wanted_sources.held_whole(document))
    missing = sorted(set(wanted) - {d.name for d in kept})
    if missing:
        run.log("Resume: " + ", ".join(missing) + " in supplied/ changed or "
                "went missing since the run read it; not read again.")
    return authorization


def _reground_input(claims, pending: str) -> str:
    """Pass 3a's input for the claims the answer can help, with what it
    brought: the same shape as the first grounding's, scoped to them."""
    entities = sorted({e for c in claims for e in c.entities})
    return (
        f"Factual claims:\n{json.dumps([vars(c) for c in claims])}\n\n"
        f"Deduplicated entities to research (search each ONCE, map results "
        f"back to every claim referencing it):\n{json.dumps(entities)}"
        + pending)


def _review_stage(run: PipelineRun, progress: _Progress, model: str,
                  provider_name: str, authorization, review,
                  enabled: bool = False, effort: str | None = None,
                  activity=None, outlined: bool = False):
    """ROADMAP_v2 §20. Opt-in review of the finished run, with every
    correction consented to individually.

    §22: a generator, because it logs, checkpoints and runs a pass. It
    takes the run's _Progress rather than making its own, so review.py's
    trace lines -- which never checkpointed at all before §22 -- land on
    the same watermark as everything else.

    Called from INSIDE the orchestrator (V3) rather than left to each
    shell. The obvious alternative -- a post-pipeline stage the caller
    invokes, mirroring write_run_artifacts -- is exactly the shape that
    produced this project's live asymmetry: that function has one
    production call site, so /research in the TUI writes no output
    directory at all. The consent OBJECT still comes from the shell,
    because only a shell knows how to reach a human.

    `enabled` and `review` are SEPARATE on purpose. "The user asked for a
    review" and "someone can be asked about its findings" are different
    facts, and collapsing them loses the case that matters: --review on a
    piped run must still produce findings and still change nothing (V6).
    If the consent object alone enabled the stage, that run would skip the
    review entirely and report nothing at all.

    A consent object with `enabled` false still runs it, because a caller
    that went to the trouble of building one wants the review.

    Batch 25 (#139): effort inherits into the reviewer (V7's rule applied
    to one more axis) and into the re-synthesis pass below.

    `outlined` is whether the first synthesis had the draft's outline (§110,
    AD4). The re-synthesis is given it too, or accepting one correction would
    also rearrange the report.
    """
    if not enabled and review is None:
        return

    from core.reasoning import review as review_module

    # ROADMAP_v3 §108 (PW5). The reviewer's calls and the refinements the
    # consent walk makes count under "Review"; its time is the reviewer's
    # alone, since the walk waits on a person. The re-synthesis below is
    # Final synthesis again, counted as that.
    counted = _Counted(REVIEW_LABEL)
    try:
        findings, thread_id = review_module.run_review(
            run, model, provider_name, authorization, effort=effort,
            activity=activity)
    except Exception:
        counted.settle(run.trace, "failed")
        raise
    counted.stop_clock()
    run.log(f"Review: {len(findings)} finding(s) raised.")
    # The findings' CONTENT is durable from this checkpoint on (review
    # r1-2): a kill during the consent walk used to leave only the count,
    # with what the reviewer found unrecoverable. Trace is serialized by
    # every update_pipeline_run, so this needs no new column (V8).
    for f in findings:
        target = f.get("claim_id") or "report"
        excerpt = str(f.get("proposed") or "")[:80]
        run.log(f"Review: finding -- {f.get('kind')} correction to {target}"
                + (f": {excerpt}" if excerpt else ""))
    yield from progress.checkpoint()

    try:
        decisions = review_module.walk_consent(
            findings, review, run, model=model, provider_name=provider_name,
            thread_id=thread_id, authorization=authorization, effort=effort,
            # §47's sink, for the refinement calls the walk can make. Every
            # hop is a place it can be dropped, and this one was.
            activity=activity)
    except Exception:
        counted.settle(run.trace, "failed")
        raise
    finally:
        counted.close()
    counted.settle(run.trace)
    run.subagent_reviews = decisions
    yield from progress.checkpoint()

    # Deferred commit (review f4): corrections land on a copy, and the
    # live claims/report change only after the re-synthesis succeeds. A
    # failed re-synthesis therefore persists a consistent record -- the
    # pre-fix order stored corrected claims beside the stale report.
    changed, corrected, applied = review_module.apply_deferred(run, decisions)
    if changed:
        original_claims = run.claims
        run.claims = corrected
        try:
            run.final_report = yield from _run_pass(
                "Final synthesis",
                _with_outline(run, _synthesis_input(
                    run, review_module.synthesis_directives(decisions)), outlined),
                model, provider_name, authorization=authorization,
                trace=run.trace,
                pass_threads=run.pass_threads,
                effort=effort,
                activity=activity,
            )
        except Exception as e:
            # CONTAINED, not re-raised. A provider error on this one call
            # is the same transient class as a reviewer call failing, and
            # f1 settled that an optional stage must not flip a finished
            # ten-pass run to status='failed'. The deferred commit already
            # guarantees a consistent record: the pre-review claims and the
            # report generated from them, which is a complete run's output
            # minus the corrections -- and the trace says which.
            #
            # A failure that escapes this STAGE (a bug, not a transient
            # provider error) still reaches the pipeline's except and
            # records status='failed'. That distinction is the whole
            # policy, and both halves are test-pinned.
            logger.exception("Review re-synthesis failed; corrections not applied.")
            run.claims = original_claims
            review_module.log_outcomes(run, decisions, applied, committed=False)
            run.log(f"Review: re-synthesis failed ({e}); accepted corrections "
                    f"NOT applied -- claims and report left unchanged.")
            yield from progress.checkpoint()
            return
        review_module.log_outcomes(run, decisions, applied, committed=True)
        # NOT re-reviewed. The regress is cut deliberately: a review of the
        # re-synthesised report would need its own consent pass, and so on.
        run.log(f"Review: {len(applied)} correction(s) accepted; final "
                f"synthesis re-run. The re-synthesised report is not "
                f"re-reviewed.")
    else:
        review_module.log_outcomes(run, decisions, applied, committed=False)
        run.log("Review: no correction applied; report unchanged.")
    yield from progress.checkpoint()


def _stage(pass_id: str):
    """One event for a stage that made ZERO model calls (§26).

    A separate kind from pass_start/pass_complete rather than a pair of
    those, because a code stage cannot meaningfully be "running": it
    completes in the time it takes to yield, and a consumer that showed it
    as in-progress would be showing a state that never exists. Pass 5 and
    Pass 6c are passes by the pipeline's numbering and stages by their
    cost, and this is the field that says which.

    Before this, every zero-LLM stage was invisible to both shells -- not
    by decision but because _run_pass was the only thing that emitted a
    boundary, and it wraps a model call. So a sidebar showed Pass 4
    followed by Pass 6a with the tiering that decided which claims were
    flagged in between, unmentioned.
    """
    yield PipelineEvent(kind="stage", pass_id=pass_id)


def _tier_events(run: PipelineRun):
    """One claim_tiered event per claim, after a tiering pass.

    Called after EVERY run_confidence_tiering() -- Pass 5 and each 6b
    round -- so a consumer sees a claim's tier change rather than only
    its first value. Repeats are by design: the events are a stream of
    "this is the tier now", and a panel re-renders from the latest.

    Derived from run.claims after the fact rather than emitted inside
    confidence_scoring.py, which makes zero LLM calls and knows nothing
    about events; §22's own warning about two writers of related data
    applies to the tiering just as it does to the trace.
    """
    for claim in run.claims:
        yield PipelineEvent(kind="claim_tiered", claim_id=claim.id,
                            tier=claim.confidence_tier)


def _apply_fallback(claim: Claim, weights: dict | None = None) -> None:
    """D2 exhausted branch -- pure code, no LLM call.

    ROADMAP_v3 §105. THE TIER IS LEFT AS PASS 6b SCORED IT (XR1). This
    used to set UNVERIFIED whatever the claim had earned, so a partly
    grounded claim scoring 0.45 (LOW) was published under the label of a
    claim nothing supports, beside a score_breakdown still saying 0.45 --
    one label for two facts, and a breakdown that no longer recomputed
    the tier (B10). Running out of rounds is recorded where it belongs,
    in `loop_exhausted` and the annotation.

    The published text is the last revision (XR3): it is the text 6b
    grounded and critiqued (revalidate.md scores "the REVISED text, not
    the original"), so it is the text the kept tier belongs to. `text`
    still holds what the claim was first stated as, and the report's
    "where the evidence is thin" section shows both."""
    claim.loop_exhausted = True
    claim.annotation = thin_evidence.annotation(claim, weights)
    claim.final_text = claim.revision_text or claim.text


def _revision_request(claim: Claim, premises=(), weights=None) -> dict:
    """One claim's entry in Pass 6a's batch: the claim and the feedback
    that put it there.

    `premise_feedback` only on a conclusion that was sent back for a weak
    premise (ROADMAP_v3 §111, DG14): `premises` is the claims it was sent back
    for, each given as it now stands with the reason it is weak. What to do
    with one is in revise_weak_premises.md, which a run that sends none back
    is not given.

    `disagreement_feedback` only on a contested claim (ROADMAP_v3 §90),
    because D1 may have flagged it for that alone, and 6a cannot address a
    reason it is not given. `revise.md` says what to do with one."""
    entry = {
        "claim": vars(claim),
        "critic_feedback": {"fallacies": claim.fallacies, "contradictions": claim.contradictions},
        "grounding_feedback": claim.grounding_sources,
        "assumption_flags": claim.assumption_flags,
    }
    if is_contested(claim):
        entry["disagreement_feedback"] = {
            # Deduplicated, as the consistency score it came from is (B8).
            "asserted_by": len(set(claim.asserted_by_candidates)),
            "of": claim.score_breakdown["consistency_denominator"],
        }
    if premises:
        entry["premise_feedback"] = [
            {"claim_id": premise.id,
             "text": thin_evidence.published_text(premise),
             "tier": premise.confidence_tier,
             "limited_by": thin_evidence.reason(premise, weights)}
            for premise in premises]
    return entry


# ============================================================================
# ---- The pipeline ------------------------------------------------------
# ============================================================================

def run_pipeline_to_completion(gen) -> PipelineRun:
    """Consumes a stream_deep_research_pipeline() generator fully,
    discarding intermediate events, and returns the finished PipelineRun.

    The exact counterpart of core.loop.run_to_completion(), including the
    RuntimeError: a generator that ends without its terminal event has a
    bug, and returning None instead would push the failure into whichever
    caller dereferences the run first.
    """
    final = None
    for event in gen:
        if event.kind == "run_complete":
            final = event.run
    if final is None:
        raise RuntimeError(
            "Pipeline generator completed without yielding a run_complete event"
        )
    return final


def stream_deep_research_pipeline(
    user_query: str | None,
    model: str,
    provider_name: str = DEFAULT_PROVIDER,
    ensemble_mode: bool | None = None,
    ensemble_n: int | None = None,
    authorization=None,
    review=None,
    subagent_review: bool | None = None,
    effort: str | None = None,
    # §47. Threaded like `authorization` beside it, and for the same
    # reason: both are run-scoped values the layers between here and
    # the model call only forward. Batch 59 stopped at
    # stream_deep_research_mode's signature; this is the rest of it.
    activity=None,
    resume=None,
    # ROADMAP_v3 §113 (WT5). The channel the run asks its own question
    # through, about the sources it could not read; None where nobody can
    # answer. `unattended` is why it is None when the user said so, for
    # the record.
    ask=None,
    unattended: bool = False,
    # ROADMAP_v3 §113 (WT2). Pass 0 and Pass 1 only, ending 'scouted' on
    # the list of sources the draft could not read; a new run's mode.
    scout: bool = False,
    # ROADMAP_v3 §115 (ME5, ME8). A study's knock-out arm, by name: the run
    # goes without that arm's pass and tells the passes after it. Studies
    # only -- no shell flag passes it -- and a resume keeps the arm the run
    # was started as. None is the whole pipeline.
    knock_out: str | None = None,
    # (ME6) (parent run id, kept save point): a study arm's run that starts
    # from that run as it stood at that boundary, as a new run.
    branch=None,
    # (ME6) Called with (stage, point) at each boundary a study's arm may
    # branch from (`knockout.BRANCH_STAGES`); a study's pipeline cell
    # keeps them. None keeps nothing.
    keep_points=None,
    # (ME10) A study's trial arm, by name: the run goes with that one
    # proposed change added, under `knock_out`'s rules, and tells no other
    # pass. None is the pipeline as it ships.
    trial: str | None = None,
):
    """The pipeline, as a generator of PipelineEvents (§22). The terminal
    `run_complete` event carries the finished PipelineRun.

    ABANDONMENT (§22, recorded rather than fixed). A consumer that stops
    iterating early -- a TUI quitting mid-run -- raises GeneratorExit
    inside the try below, which `except Exception` deliberately does not
    catch. The record therefore stays status='running', populated through
    the last checkpoint. That is honest: the run was abandoned, not
    failed, and forcing 'failed' would make an interrupted run
    indistinguishable from a broken one. Both shipped consumers drain
    fully.

    authorization (§25): a core.approval.RunAuthorization built by the
    shell that launched this run, or None for the pre-§25 behaviour (no
    grants, nobody to ask, every approval-gated tool hidden from every
    pass). Carried, not interpreted -- the decisions about WHAT may be
    granted live in core/reasoning/authorization.py, and the enforcement
    lives in core/loop.py.

    review (§20): a core.interaction.ResponseChannel, or None (§23 moved
    it there from core.approval.ReviewConsent). Carried the same
    way and for the same reason -- only a shell knows how to reach a
    human. A SECOND parameter rather than a field on the authorization
    bundle: that bundle answers "may this gated call proceed?" and this
    answers "may this edit be applied?". None means nothing is applied,
    even when the review itself runs (V6).

    subagent_review (§20/D9): whether the review stage runs at all. None
    falls back to config.SUBAGENT_REVIEW, matching ensemble_mode's
    pattern. Separate from `review` because --review on a piped run must
    still produce findings while applying nothing.

    resume (ROADMAP_v3 §98): the id of a failed or abandoned run to pick
    up instead of starting one; `user_query` is then the record's own and
    the argument is ignored. core/reasoning/resume.py rebuilds the run and
    says where it stopped, BEFORE anything changes -- a run it refuses
    raises ResumeRefused here and keeps its status. After that the run
    goes through this same body: a stage it completed is skipped (RS1),
    the pass it failed in continues its own thread (RS4), and the run ends
    'complete' or 'failed' like any other. The model, effort and critic
    are the ones passed now (RS8), and authorization is the shell's again,
    because a grant is never stored (R12).

    A RESUME POINT is saved at the end of every stage (RS2), through
    `_Progress.checkpoint(done=...)`. That is the only place it is written,
    so it always names a boundary the run reached in full.

    trial (ROADMAP_v3 §115, ME10-ME12) is a study's too:
    core/reasoning/trial_arms.py says what each arm adds, to which passes.

    knock_out, branch and keep_points (ROADMAP_v3 §115, ME5-ME8) are a
    study's: core/reasoning/knockout.py says what each arm removes, and
    core/reasoning/study_run.py is their one caller. A removed pass's stage
    ends on a line saying so and changes nothing but what it would have
    produced, left empty; every later pass's input ends with the line
    `knockout.told` adds. A branch is rebuilt by `resume.branch` and then
    goes through this body as a resume does, as a new run."""
    ensemble_mode = config.ENSEMBLE_MODE if ensemble_mode is None else ensemble_mode
    subagent_review = (config.SUBAGENT_REVIEW if subagent_review is None
                       else subagent_review)

    # §10 revisit (E4). `ensemble_n` is vestigial: N is len(ENSEMBLE_MODELS)
    # now, because a separately configured count could disagree with the
    # roster that produced the candidates, and the denominator of a
    # confidence score must not be able to lie. The parameter and the
    # settings.json key are KEPT rather than removed -- unknown settings keys
    # raise, so deleting the key would make every existing settings.json that
    # sets it fail to load.
    if ensemble_n is not None:
        logger.warning(
            "Ignoring ensemble_n=%s: the number of candidates is "
            "len(ensemble_models) now (ROADMAP §10 revisit, E3). "
            "Change the roster in config.yaml to change N.",
            ensemble_n,
        )

    roster = _ensemble_roster(ensemble_mode)
    if scout and resume is not None:
        # §113 (WT2). A resumed run goes on in its own mode: a scout's
        # resume is the rest of the run, and a full run's is not a scout.
        raise ValueError("scout starts a new run; a resumed run keeps the "
                         "mode it was started in")
    if knock_out is not None and knock_out not in knockout.BY_ARM:
        raise ValueError(f"there is no knock-out arm {knock_out!r}")
    if trial is not None and trial not in trial_arms.BY_ARM:
        raise ValueError(f"there is no trial arm {trial!r}")
    if knock_out is not None and trial is not None:
        raise ValueError("a run is one study arm: a knock-out or a trial")
    if (knock_out is not None or trial is not None) and scout:
        raise ValueError("a scout is not a study's arm")
    if branch is not None and ((knock_out is None and trial is None)
                               or resume is not None):
        # §115 (ME6). A branch is a NEW run of an arm, never a resume.
        raise ValueError("a branch starts a new run of a study's arm")

    # ROADMAP_v3 §98. A resume is prepared BEFORE the record is touched, so a
    # refusal leaves a failed run failed. `point` stays None for a new run,
    # and every `done()` below is then False. The module is bound on both
    # branches: the log lines further down use it whenever `point` is set,
    # and a name bound on one branch only reads to a checker as unbound.
    from core.reasoning import resume as resume_module
    point = None
    if resume is not None:
        point = resume_module.prepare(resume)
        # §115 (ME8). A knock-out run goes on as the arm it was started as,
        # however it is resumed; one this build has no arm for is refused
        # before anything changes, as an unknown stage is. Only a string
        # names an arm, as only True is a scout below: a stand-in point
        # (the suite builds them from MagicMock) carries a truthy attribute.
        started_as = point.knock_out if isinstance(point.knock_out, str) else None
        if started_as is not None and started_as not in knockout.BY_ARM:
            raise resume_module.ResumeRefused(
                f"it was started as the knock-out arm {started_as!r}, "
                "which this build does not have")
        tried_as = point.trial if isinstance(point.trial, str) else None
        if tried_as is not None and tried_as not in trial_arms.BY_ARM:
            raise resume_module.ResumeRefused(
                f"it was started as the trial arm {tried_as!r}, which this "
                "build does not have")
        if ((knock_out is not None and knock_out != started_as)
                or (trial is not None and trial != tried_as)):
            raise ValueError("a resumed run keeps the arm it was started as")
        knock_out, trial = started_as, tried_as
        run = point.run
        user_query = run.user_query
    elif branch is not None:
        # §115 (ME6). Refused before any record is made, as a resume is.
        point = resume_module.branch(*branch)
        run = point.run
        user_query = run.user_query
    else:
        run = PipelineRun(user_query=user_query)
    knock = knockout.BY_ARM.get(knock_out)
    run.knock_out = knock_out
    on_trial = trial_arms.BY_ARM.get(trial)
    run.trial = trial
    if knock is not None or on_trial is not None:
        # §115 (ME8). Run as its study runs its pipeline cell, however it is
        # resumed: no §20 review, whose corrections would be a change the
        # full run beside it never had, and which can write the synthesis
        # the without-synthesis arm leaves out.
        subagent_review, review = False, None

    def removed(pass_id: str) -> bool:
        """Whether this run's knock-out arm removes `pass_id` (§115, ME5)."""
        return knock is not None and pass_id in knock.removed

    def told(pass_id: str, text: str) -> str:
        """A pass's input, with the line a pass after a removed one is
        told (§115, ME7)."""
        return knockout.told(knock, pass_id, text)

    def tried(pass_id: str, text: str) -> str:
        """A pass's input, with what a trial arm adds to it, and the trace
        line saying so (§115, ME11)."""
        block, line = trial_arms.added_input(on_trial, pass_id, run)
        if line:
            run.log(line)
        return f"{text}\n\n{block}" if block else text

    def done(stage: str, round_no: int = 0) -> bool:
        return point is not None and point.done(stage, round_no)

    # ROADMAP_v3 §113 (WT2). A scout that stopped before the end of Pass 1
    # goes on as one; one that reached it resumes into the after-draft
    # question, with the files put in its folder since, and the rest.
    # `is True`: a point's flag, not anything truthy standing in for one.
    resuming_scout = False
    if point is not None and point.scout is True:
        if point.done("Pass 1"):
            resuming_scout = True
        else:
            scout = True

    # §45 (SQ2). RUN-SCOPED, and attached to every pass rather than only to
    # the two that ground. The question it answers is "what did this run
    # retrieve from this URL", which is not a per-pass question: a page
    # Pass 1 fetched and Pass 3a then cited without re-fetching is still
    # evidence about that URL, and scoping the corpus to 3a would report
    # no captured text for it and fall back to the model's own number.
    corpus = SourceCorpus()
    corpus.workspace.started_at = _workspace_started_at(point)
    # ROADMAP_v3 §106 (SO1, SO3). fetch_url reaches the corpus through the
    # authorization bundle, as read_source reaches the supplied files, so
    # every pass, retry and resume of this run hands it each fetch's whole
    # text and reads a page the run already holds from it. A run started
    # with no bundle gets an empty one, which grants nothing: no tools, no
    # budget, no one to ask -- what None meant.
    if authorization is None:
        from core.approval import RunAuthorization
        authorization = RunAuthorization()
    authorization.corpus = corpus

    # §45 (SQ2). Resolved ONCE, before Pass 0, so the warning about
    # running without one is the first thing the trace says rather than
    # something a reader meets forty lines in beside a score it already
    # explains. One scorer for the whole run, because its vector cache and
    # its give-up flag are both run-scoped: a claim is embedded once
    # however many sources it has, and a provider that is down stays down.
    scoring_knobs = effective_source_scoring(warn=True)
    scorer = make_scorer(run, floor=scoring_knobs["similarity_floor"],
                         ceiling=scoring_knobs["similarity_ceiling"])

    # §45 (SQ9). OFF by default, so an out-of-the-box run makes no call
    # the user did not ask for. One lookup object for the run, for the
    # scorer's reason: its cohort cache and its give-up flag are both
    # run-scoped.
    scholar = ScholarLookup(knobs=scoring_knobs)

    # ROADMAP_v3 §106 (SO8), §110 (AD4), §111 (DG11), §112 (LG21), §116 (QA3). The changes
    # config.yaml makes for any run, each off as shipped. Read ONCE, so a pass's prompt and
    # its input cannot disagree about one, nor a re-synthesis with the first.
    # An arm that tries one brings it itself, and is not given it twice.
    outlined = config.SYNTHESIS_OUTLINE and trial != trial_arms.WITH_OUTLINE
    # Pass 1 is told of the plan's searches only when the plan is still to be
    # written or holds some: a resumed run's was written under the setting of
    # that day, and a knock-out arm can have no plan at all.
    widened = (config.PLAN_WIDER_QUERIES
               and trial != trial_arms.WITH_WIDER_QUERIES
               and not removed("Pass 0")
               and (not done("Pass 0") or bool(trial_arms.wider_queries(run.plan))))
    reading = (config.READ_WHOLE_SOURCES
               and trial != trial_arms.WITH_WHOLE_SOURCES)
    # QA6: the ask after the draft goes with the words, whoever brought them.
    finish_reading = reading or trial == trial_arms.WITH_WHOLE_SOURCES
    together = (config.READ_PAGES_TOGETHER
                and trial != trial_arms.WITH_PAGES_AT_ONCE)
    asked_lineage = (config.COMPLETENESS_LINEAGE
                     and trial != trial_arms.WITH_LINEAGE)
    # Likewise a run that has a lineage, or is about to build one. A resumed
    # run can hold one built before the lookup was turned off.
    lineaged = asked_lineage and (scholar.enabled or bool(run.lineage))
    # §111 (DG11). A round sent back under the setting is finished under it,
    # whatever the setting says when the run is resumed: the claims in it are
    # there for no other reason. With the revision loop removed there is no
    # round to add.
    rechecks = ((config.RECHECK_CONCLUSIONS or bool(run.rechecked))
                and trial != trial_arms.WITH_RECHECK
                and not removed("Pass 6a") and not done("Pass 6c"))
    given = {setting: system_prompts.SETTING_PROMPTS[setting]
             for setting, on in (("plan_wider_queries", widened),
                                 ("read_whole_sources", reading),
                                 ("read_pages_together", together),
                                 ("completeness_lineage", lineaged),
                                 ("recheck_conclusions", rechecks),
                                 ("synthesis_outline", outlined)) if on}
    # ROADMAP_v3 §115 (ME11). What those and a trial arm add to their passes'
    # prompts, on the bundle for the corpus's reason. Set rather than left, so
    # a bundle used twice carries nothing over, and joined, because an arm can
    # change a pass a setting changes too.
    def additions() -> dict:
        """The recheck's words wait until the run has sent a conclusion back
        (§111, DG14): Pass 6a runs in every round of the loop, and up to that
        round a run is what it would be without them."""
        words = {}
        for name, added in (*given.items(),
                            (trial, on_trial.additions if on_trial else {})):
            if (name in ("recheck_conclusions", trial_arms.WITH_RECHECK)
                    and not run.rechecked):
                continue
            words = trial_arms.joined(words, added)
        return words

    authorization.pass_additions = additions()

    # §45 (SQ6). Both knob sections resolved ONCE, here, with warn=True so
    # a mistyped weight is said once per run rather than once per claim --
    # `effective_compaction`'s gating, for its reason. score_claim stays a
    # pure function of its arguments, and a run's numbers cannot change
    # halfway through it.
    confidence_weights = effective_confidence(warn=True)
    # §110 (AD1): kept on the run, so the annotated draft, written after
    # the run, gives a flagged claim the reason this run's scoring gave it.
    run.confidence_weights = confidence_weights

    # §25 audit trail: ONE list, shared, not two kept in step. The run and
    # the authorization bundle now refer to the same object, so a granted
    # call is visible on the PipelineRun the moment it happens -- including
    # at every §5 checkpoint and on the FAILURE path, which is where an
    # unattended run's record matters most. Copying at the end instead
    # would lose the trail on exactly the runs most worth auditing, and two
    # writers of related data is the bug shape §22 warns about by name.
    # A resumed run's earlier calls go to the FRONT of the shared list, so
    # its granted_calls.json is the whole run's trail, in order.
    authorization.granted_calls[:0] = run.granted_calls
    run.granted_calls = authorization.granted_calls

    # ROADMAP §11: resolve critic provider/model once. When no critic is
    # configured these fall back to the main provider/model — no-op
    # routing.
    #
    # §45 (SQ7): through pipeline_models.resolve rather than
    # config.CRITIC_MODEL directly, so a `/critic` choice reaches the CLI,
    # the TUI and a spawned run alike. That function owns the precedence —
    # the user-tier store outranks config.yaml — and owning it in one place
    # is the point: §11 gave this routing to the harness config alone, which meant
    # the methodology's own "a model must not check its own output" was
    # available only to whoever could edit the checkout.
    critic = pipeline_models.resolve("critic")
    critic_provider = critic["provider_name"] if critic else provider_name
    critic_model = critic["model"] if critic else model

    settings = run_settings.capture(
        model=model, provider=provider_name, critic=(critic_provider, critic_model),
        effort=effort, roster=roster, scorer=scorer, source_scoring=scoring_knobs,
        confidence=confidence_weights, scholar_enabled=scholar.enabled,
        authorization=authorization, review_enabled=subagent_review, review=review,
        ask=ask, unattended=unattended, scout=scout or resuming_scout,
        resume_point=point, max_rounds=MAX_RETRIES, json_retries=MAX_JSON_RETRIES,
        knock_out=knock, trial=on_trial,
        branched_from=point.branched_from if point else None,
        given=given,
    )
    # Save settings with the status change, before the first model call.
    # A branch is a new run (§115, ME6), with a record of its own.
    if point is None or branch is not None:
        run.run_id = create_pipeline_run(user_query, settings=settings)
        run.settings_history = [settings]
    else:
        run.settings_history = reopen_pipeline_run(run.run_id, settings=settings)
    usage_view.count_run(usage_view.RESEARCH)

    # ROADMAP_v3 §108 (PW5). The run's own tally, carried on from what its
    # record holds when this is a resume, and entered below for as long as
    # the run goes: every call any pass causes is recorded into it at the
    # loop's one recording point.
    progress = _Progress(run, emitted=point.trace_length if point else 0,
                         usage=usage_view.RunUsage.from_dict(run.usage))

    # §98. What a resume point needs that is not on the run: how many
    # ensemble candidates the scores count out of, and which thread holds
    # Pass 1's text (one per candidate). Both are restored on a resume.
    effective_n = point.effective_n if point else 0
    pass1_threads = list(point.pass1_threads) if point else []

    # ROADMAP_v3 §104 (OC2, OC11). How many claims a JSON pass asks about
    # in one call, read once so a run is cut the same way throughout and
    # run_settings records the number it used. `in_progress` is the batched
    # pass part way through, which every save point carries until that
    # pass's own stage ends; `boundary` is the last stage saved, which a
    # save point between two batches names.
    claims_per_call = config.RESEARCH_CLAIMS_PER_CALL
    in_progress = None
    boundary = ((point.stage, point.round, list(point.flagged))
                if point is not None else (None, 0, []))

    def mark(stage: str, round_no: int = 0, batch=()) -> dict:
        nonlocal in_progress, boundary
        from core.reasoning.resume import snapshot
        if (in_progress is not None and in_progress["pass"] == stage
                and in_progress["round"] == round_no):
            in_progress = None
        boundary = (stage, round_no, list(batch))
        return snapshot(run, stage, round_no=round_no, flagged=batch,
                        effective_n=effective_n, pass1_threads=pass1_threads,
                        scout=scout, in_progress=in_progress,
                        knock_out=knock_out, trial=trial)

    def keep(done_point: dict) -> None:
        """§115 (ME6). Hand a boundary's save point to `keep_points`, with
        the run it belongs to and how much of its trace was written then,
        for a study's arm to branch from. Warned, never raised: like a
        resume point, it is an aid to a later run and no reason to fail
        this one."""
        if keep_points is None or done_point.get("stage") not in knockout.BRANCH_STAGES:
            return
        try:
            # A COPY, taken now: `snapshot` holds each claim's own `vars()`,
            # so a point kept by reference would change as later passes
            # change the claims -- measured, the point kept at gate D0 showed 3a's
            # grounding by the end of the run. A resume point is safe only
            # because it is written as JSON at once.
            kept = json.loads(json.dumps(dict(
                done_point, run_id=str(run.run_id), trace_length=len(run.trace))))
            keep_points(done_point["stage"], kept)
        except Exception:  # noqa: BLE001 -- see the docstring
            logger.warning("Could not keep the save point after %s for run %s.",
                           done_point.get("stage"), run.run_id, exc_info=True)

    def via(pass_id: str) -> dict:
        """The §98 arguments one pass is given: its thread is recorded as
        it opens (RS3), and a resume hands the failed pass its own (RS4).
        And §99's: the run's checkpoint, so a pass's retry line is saved
        and shown the moment its parse fails (SR3)."""
        return {"on_thread": progress.recorder(pass_id),
                "resume_thread": point.take_thread(pass_id) if point else None,
                "checkpoint": progress.checkpoint}

    def batched(pass_id: str, claims, ask, apply, *, model: str,
                provider_name: str, round_no: int = 0, did: str,
                noun: str):
        """ROADMAP_v3 §104 (OC2, OC11, OC12). One JSON pass over `claims`,
        a batch at a time, one after another. Returns how many claims the
        batches applied to, a resumed attempt's earlier batches included.

        `ask(batch)` is the pass input for a batch and `apply(batch,
        payload)` applies one batch's answer, scoped to that batch, and
        returns how many of its claims it reached. `did` and `noun` word
        the line each batch ends on.

        A list of `research_claims_per_call` claims or fewer is ONE batch
        holding every claim, asked exactly what the pass asked before OC2,
        with no line or save point of its own. Several batches each end on
        a save point naming the claims answered so far, so a resume asks
        only for the claims left (OC11) and continues a failed batch in its
        own thread. A batch the output ceiling cuts is asked again as two
        halves, once: a half that is cut fails the pass, naming the ceiling
        as OC1 does.
        """
        nonlocal in_progress
        claims = list(claims)
        answered, applied = (point.answered(pass_id, round_no)
                             if point is not None else ([], 0))
        finished = set(answered)
        left = [c for c in claims if c.id not in finished]
        units = []
        pending = (point.pending_batch(pass_id)
                   if point is not None and left else None)
        if pending is not None:
            ids, halved = pending
            wanted = None if ids is None else set(ids)
            first = [c for c in left if wanted is None or c.id in wanted]
            if first:
                units.append((first, point.take_thread(pass_id), not halved))
                left = ([] if wanted is None
                        else [c for c in left if c.id not in wanted])
        units.extend((batch, None, True)
                     for batch in claim_batches.batches(left, claims_per_call))
        many = len(units) > 1 or bool(answered)
        if answered:
            in_progress = {"pass": pass_id, "round": round_no,
                           "answered": list(answered), "applied": applied}
            run.log(f"{pass_id} resumes with {len(answered)} of its "
                    f"{len(claims)} {noun} answered before it stopped, and "
                    f"asks about the {len(claims) - len(answered)} left.")
        elif many:
            run.log(f"{pass_id} takes its {len(claims)} {noun} in "
                    f"{len(units)} batches of up to {claims_per_call} "
                    f"(research_claims_per_call), each claim with the others "
                    f"that name the same entity first.")
        finished_batches = 0
        while units:
            batch, thread, halvable = units.pop(0)
            number, total = finished_batches + 1, finished_batches + 1 + len(units)
            ids = [c.id for c in batch]
            # Halved only once, only with batching on, and only a batch that
            # has two claims to split: any other cut fails the pass, as OC1.
            halve = bool(claims_per_call) and halvable and len(batch) > 1
            try:
                text = yield from _run_pass_with_json_retry(
                    pass_id, told(pass_id, ask(batch)), model, provider_name,
                    run.trace,
                    authorization=authorization, corpus=corpus,
                    pass_threads=run.pass_threads, claim_ids=ids,
                    effort=effort, activity=activity,
                    on_thread=progress.recorder(
                        pass_id, claims=ids if many else None,
                        halved=not halvable),
                    resume_thread=thread, checkpoint=progress.checkpoint,
                    cut_is_handled=halve)
            except CutOffAnswer:
                if not halve:
                    raise
                first, second = claim_batches.halves(batch)
                units[:0] = [(first, None, False), (second, None, False)]
                many = True
                # Saved under the same boundary, so the cut batch's thread
                # is behind it: a resume continues the half that fails, not
                # the batch the halves replaced.
                yield from progress.checkpoint(
                    f"{pass_id}, batch {number} of {total}: its {len(batch)} "
                    f"{noun} were cut off at the output ceiling, so they are "
                    f"asked again as two halves of {len(first)} and "
                    f"{len(second)}.", done=mark(*boundary))
                continue
            reached = apply(batch, _parse_json_response(text))
            applied += reached
            answered.extend(ids)
            finished_batches += 1
            if many:
                in_progress = {"pass": pass_id, "round": round_no,
                               "answered": list(answered), "applied": applied}
                yield from progress.checkpoint(
                    f"{pass_id}, batch {number} of {total}: {did} {reached} "
                    f"of {len(batch)} {noun}.", done=mark(*boundary))
        return applied

    def outside_scope(batch, every, scope: str, why: str) -> tuple:
        """The `scope` and `why` a batch's dropped answers are traced with
        (§66 A26): the pass's own when the batch is every claim it asks
        about, and the batch's when the claims were split (§104, OC2) --
        an answer about a claim in another batch is that batch's to give."""
        if len(batch) == len(every):
            return scope, why
        return (f"its batch of {scope}",
                "each claim is answered for in its own batch, and only that "
                "batch's answer is applied to it.")

    def dropped_note(later: list, batch, *entry_lists, pass_id: str,
                     every, scope: str, asked: str, why: str) -> None:
        """Hold a batch's "dropped" line (§66 A26) until the pass's result
        line is written. The first line a pass's id begins is its RESULT to
        every reader of a trace by prefix (`usage_view.pass_line` says why),
        and each pass wrote its result before this line; a batch applied
        before that result is written must not put it first."""
        scope, why = outside_scope(batch, every, scope, why)
        later.append(partial(_note_entries_outside_the_batch, run, batch,
                             *entry_lists, pass_id=pass_id, scope=scope,
                             asked=asked, why=why))

    # §98. A new run has a resume point before its first pass: "nothing
    # completed yet". Without it a run that failed in Pass 0 would carry no
    # point, which is what marks a run recorded before §98, and would be
    # read from its trace instead.
    if point is None:
        progress.save_point(mark(None))
    elif branch is not None:
        # §115 (ME6). The branch's own record starts at its boundary, so a
        # branch stopped before its next stage resumes from there.
        progress.save_point(mark(point.stage, point.round, point.flagged))
    # ROADMAP_v3 §113 (WT3). The run's folder for supplied sources, made
    # as the run starts so it exists before the question names it -- and
    # only where the question can be asked, or where a scout's resume will
    # read it (WT2).
    supplied_folder = (wanted_sources.prepare_folder(run.run_id)
                       if (ask is not None and not unattended) or scout
                       or resuming_scout else None)

    # Entered here, with the try below as its only way out.
    tallying = usage_view.enter_run(progress.usage)
    previous_settings = run_settings.enter_attempt(run.run_id, settings)
    try:
        # --- §98: a resume says where it picks up, before anything runs ---
        yield PipelineEvent(kind="run_started", text=str(run.run_id))
        if knock is not None and point is None:
            run.log(knockout.fresh_line(
                knock, "the plan is the pipeline's first pass"
                if knock.first == "Pass 0"
                else "it was given no save point to branch from"))
        if on_trial is not None and point is None:
            run.log(trial_arms.fresh_line(
                on_trial, "the plan is the pipeline's first pass"
                if on_trial.first == "Pass 0"
                else "it was given no save point to branch from"))
        if point is not None:
            if branch is not None:
                arm, arms = ((knock, knockout) if knock is not None
                             else (on_trial, trial_arms))
                run.log(arms.branch_line(
                    arm, point.branched_from,
                    resume_module.describe_stage(point.stage, point.round)))
            else:
                run.log(resume_module.describe(point, provider_name, model))
            # A BRANCH AS MUCH AS A RESUME, from here. Both start past passes
            # that read sources, with a corpus that holds none of them: the
            # pages are in the stored tool results of the threads the run
            # carries, and a branch carries its parent's up to its boundary.
            how = "Resume" if branch is None else "Branch"
            for note in point.notes:
                run.log(note)
            added, skipped = resume_module.rebuild_corpus(corpus, run.pass_threads)
            run.log(f"{how}: rebuilt the source corpus from {added} stored "
                    f"tool result(s)"
                    + (f"; {skipped} could not be read back and were skipped"
                       if skipped else "") + ".")
            authorization = _restore_supplied(
                run, corpus, authorization,
                folder_of=None if branch is None else point.branched_from)
            if done("Pass 3a"):
                _collect_sources(run, corpus)
            # The claims the run already has, so a panel and /claims show
            # them from the start rather than only those a later stage
            # touches.
            for claim in run.claims:
                yield PipelineEvent(kind="claim_extracted", claim_id=claim.id,
                                    text=claim.text)
                if claim.confidence_tier is not None:
                    yield PipelineEvent(kind="claim_tiered", claim_id=claim.id,
                                        tier=claim.confidence_tier)
            yield from progress.checkpoint()

        # --- Pass 0: preliminary plan ---
        if not done("Pass 0"):
            if removed("Pass 0"):
                # §115 (ME5): no plan, and the passes after are told so.
                run.plan = {}
                yield from _stage("Pass 0")
                yield from progress.checkpoint(knockout.removed_line(knock, "Pass 0"),
                                               done=mark("Pass 0"))
            else:
                run.plan = _parse_json_response((yield from _run_pass_with_json_retry("Pass 0", user_query, model, provider_name, run.trace, authorization=authorization, corpus=corpus, pass_threads=run.pass_threads, effort=effort, activity=activity, **via("Pass 0"))))
                if widened or trial == trial_arms.WITH_WIDER_QUERIES:
                    said = trial_arms.plan_said(run.plan)
                    run.log(f"Trial: {said}." if not widened
                            else f"Pass 0: {said}.")
                yield from progress.checkpoint(f"Pass 0: plan produced ({len(run.plan.get('key_entities_or_subjects', []))} key entities anticipated).", done=(kept := mark("Pass 0")))
                keep(kept)

        # --- Pass 1: initial generation (ensemble mode: N candidates) ---
        if not done("Pass 1") or resuming_scout:
            pass1_input = f"Original query:\n{user_query}\n\nPreliminary plan (loose context, may deviate freely):\n{json.dumps(run.plan)}"
            # ROADMAP_v3 §113 (WT5). A resumed run whose question was
            # already answered redrafts with that answer, not asking again.
            answered = _asked(run, wanted_sources.AFTER_DRAFT)
            if answered is not None and answered.get("pending"):
                pass1_input += answered["pending"]
            # The first attempt drafts; the second asks about what that
            # draft could not read, once, and drafts again only when the
            # answer brought something. A scout's resume has its draft
            # already, so it starts at the question (WT2).
            for attempt in ((2,) if resuming_scout else (1, 2)):
                if attempt == 2:
                    authorization, pending = yield from _ask_about_sources(
                        wanted_sources.AFTER_DRAFT, run, corpus, ask,
                        unattended, authorization, supplied_folder, progress,
                        scouted=resuming_scout)
                    if _asked(run, wanted_sources.AFTER_DRAFT) is not None:
                        # Saved now, under the stage before, so a run that
                        # dies in the redraft is not asked this again. A
                        # scout's draft is already written: with nothing to
                        # redraft, the answer is saved after it.
                        progress.save_point(
                            mark("Pass 1") if resuming_scout and not pending
                            else mark("Pass 0"))
                    if not pending:
                        break
                    run.log("Pass 1: writing the draft again with what the "
                            "answer brought.")
                    run.candidates = []
                    pass1_input += pending
                effective_n = 0
                pass1_threads = []
                if roster:
                    # A LOOP, not a comprehension: _run_pass is a generator now
                    # (§22), and a comprehension would collect generator objects
                    # without ever running a pass.
                    #
                    # One candidate per roster entry, each on its OWN provider/model
                    # (E1). No new plumbing: _run() calls api_initialization() itself
                    # and effort_for() validates against the receiving model, so a
                    # heterogeneous roster is correct by construction -- the same way
                    # §11 already routes 3a/3b/6b to critic_provider/critic_model.
                    candidates = []
                    for entry in roster:
                        label = f"{entry['provider_name']}/{entry['model']}"
                        try:
                            # §113 (WT7): with the corpus, as the
                            # single draft has it and as a resume replays
                            # every candidate's thread into it.
                            candidates.append((yield from _run_pass(
                                "Pass 1", told("Pass 1", pass1_input), entry["model"],
                                entry["provider_name"],
                                authorization=authorization, corpus=corpus,
                                trace=run.trace,
                                pass_threads=run.pass_threads, effort=effort,
                                activity=activity,
                                finish_reading=finish_reading, **via("Pass 1"))))
                        except Exception as e:
                            # NAMED, TRACED, SKIPPED (E7) -- §20's containment rule.
                            # An optional generation strategy must not flip a
                            # ten-pass run to status='failed' because one provider
                            # was unreachable. Same posture MCP takes per server.
                            message = (f"Pass 1: ensemble candidate on {label} failed "
                                       f"({type(e).__name__}: {e}) — skipped.")
                            logger.warning("%s", message)
                            run.log(message)
                            continue
                        run.log(f"Pass 1: ensemble candidate {len(candidates)} generated on {label}.")
                        # §98: which thread holds this candidate's text, for a
                        # resume to read back. The newest Pass 1 entry is this
                        # candidate's: it was recorded as the pass opened.
                        pass1_threads.append(
                            resume_module._last_thread_of(run.pass_threads, "Pass 1"))
                        # E13/#77: the record keeps every surviving candidate.
                        # The metadata half sits beside the trace's candidate-N
                        # lines so a stored asserted_by_candidates tag names
                        # models this run can still identify; the text half feeds
                        # the per-candidate artifacts and Pass 3b's input -- the
                        # two places that must be able to check a claim against
                        # what its number actually said. pipeline_storage strips
                        # `text` at serialization; see PipelineRunRecord.
                        run.candidates.append({
                            "candidate": len(candidates),
                            "provider_name": entry["provider_name"],
                            "model": entry["model"],
                            "chars": len(candidates[-1]),
                            "text": candidates[-1],
                        })

                    # Labels come from the SURVIVORS, never from position in the
                    # roster (E11). Labelling by roster position leaves a gap when a
                    # candidate fails -- "Candidate 1, Candidate 3" -- so Pass 2
                    # would tag a claim both survivors asserted as [1, 3] while the
                    # denominator said 2, and a unanimous claim would be scored as
                    # dissented-against. A silently deflated confidence score is the
                    # exact failure class this section exists to remove.
                    effective_n = len(candidates)
                    if effective_n >= 2:
                        run.raw_response = candidates[0]
                        run.log(f"Pass 1: ensemble mode — {effective_n} candidate(s) "
                                f"across {effective_n} model(s); consistency is measured "
                                f"out of {effective_n}.")
                    else:
                        # DEGRADE TO THE SINGLE-CANDIDATE PATH (E7), rather than
                        # scoring one candidate as an ensemble of one -- which would
                        # give every claim consistency 1.0, so none could ever be
                        # contested, while reporting that agreement as if it had
                        # been corroborated.
                        # ensemble_n=0 is not a degraded formula, it is the correct
                        # one when there is nothing to compare against.
                        effective_n = 0
                        if candidates:
                            run.raw_response = candidates[0]
                            run.log("Pass 1: only one ensemble candidate survived — "
                                    "no claim can be contested, since one candidate "
                                    "cannot disagree with itself.")
                        else:
                            raise RuntimeError(
                                "Pass 1: every ensemble candidate failed; there is no "
                                "response to extract claims from. See the trace for "
                                "each provider's error."
                            )
                else:
                    run.raw_response = yield from _run_pass("Pass 1", told("Pass 1", pass1_input), model, provider_name, authorization=authorization, corpus=corpus, trace=run.trace, pass_threads=run.pass_threads, effort=effort, activity=activity, finish_reading=finish_reading, **via("Pass 1"))
                    pass1_threads = [resume_module._last_thread_of(run.pass_threads, "Pass 1")]
                    run.log("Pass 1: initial generation complete.")
                if scout:
                    # §113 (WT2): a scout asks nothing; it ends on the list.
                    break
            yield from progress.checkpoint(done=mark("Pass 1"))

        # --- §113 (WT2): a scout stops here, on what it could not read ---
        if scout:
            run.scouted = True
            run.wanted_sources = wanted_sources.record(
                corpus, run.claims, run.source_asks, authorization.supplied)
            run.final_report = wanted_sources.scout_report(
                run.wanted_sources["sources"],
                supplied_folder or wanted_sources.folder(run.run_id),
                run.run_id)
            run.log(wanted_sources.scout_line(run.wanted_sources["sources"],
                                              run.run_id))
            progress.log_totals()
            yield from progress.checkpoint()
            update_pipeline_run(run.run_id, run, status=SCOUTED)
            yield PipelineEvent(kind="run_complete", run=run)
            return

        # --- §112 (LG5-LG9): the lineage of the papers Pass 1 read ---
        # Code and OpenAlex, no model call, and only while scholar_lookup is
        # on (LG6): through the run's own lookup, so its key, pace, cache
        # and failure state are the ones Pass 3a's scoring then meets. It goes
        # to lineage.json and the report's section (LG7), and to no pass but
        # Pass 3c, under `completeness_lineage` (LG21) or a study's
        # `with-lineage` arm (§115, ME10).
        if scholar.enabled and not done("Lineage"):
            yield from _stage("Lineage")
            drafts = ([entry.get("text") for entry in run.candidates]
                      if run.candidates else [run.raw_response])
            run.lineage = lineage.build(
                scholar, lineage.seed_candidates(corpus, user_query, drafts),
                max_seeds=config.LINEAGE_MAX_SEEDS,
                citers_per_seed=config.LINEAGE_CITERS_PER_SEED,
                field_limit=config.LINEAGE_FIELD_WORKS,
                field_min_citers=config.LINEAGE_FIELD_MIN_CITERS,
                group_min_share=config.LINEAGE_GROUP_MIN_SHARE,
                group_min_works=config.LINEAGE_GROUP_MIN_WORKS,
                nearby_groups=config.LINEAGE_NEARBY_GROUPS)
            for notice in scholar.take_notices():
                run.log(f"Lineage: {notice}")
            yield from progress.checkpoint(lineage.trace_line(run.lineage),
                                           done=mark("Lineage"))

        # --- Pass 2: claim extraction & classification ---
        if not done("Pass 2"):
            claims_json = _parse_json_response((yield from _run_pass_with_json_retry("Pass 2", told("Pass 2", _pass2_input(run, effective_n)), model, provider_name, run.trace, authorization=authorization, corpus=corpus, pass_threads=run.pass_threads, ensemble=effective_n >= 2, effort=effort, activity=activity, **via("Pass 2"))))
            run.claims = [_claim_from_json(c) for c in claims_json]
            # ROADMAP_v3 §111 (DG4). A premise link naming no claim of this
            # run, or the claim itself, is dropped and said, before the
            # resume point below records the claims; a cycle is said too.
            dropped = claim_graph.dropped_line(claim_graph.clean_edges(run.claims))
            for claim in run.claims:
                yield PipelineEvent(kind="claim_extracted", claim_id=claim.id,
                                    text=claim.text)
            run.log(f"Pass 2: extracted {len(run.claims)} claim(s).")
            if dropped:
                run.log(dropped)
            for line in claim_graph.cycle_lines(run.claims):
                run.log(line)
            yield from progress.checkpoint(done=mark("Pass 2"))

        # --- gate D0: route by claim type (pure code) ---
        factual_claims = [c for c in run.claims if c.type == "factual"]
        non_factual_claims = [c for c in run.claims if c.type != "factual"]
        if not done("D0"):
            yield from _stage("D0")
            yield from progress.checkpoint(
                f"D0: {len(factual_claims)} factual claim(s) routed to 3a/3b, "
                f"{len(non_factual_claims)} synthesis/speculative claim(s) routed directly to Pass 4.",
                done=(kept := mark("D0")))
            keep(kept)

        # --- Pass 3a + 3b: only for factual claims, batched by deduplicated entity ---
        if factual_claims:
            if not done("Pass 3a"):
                if removed("Pass 3a"):
                    # §115 (ME5): the factual claims stay ungrounded, so Pass 5
                    # tiers them on that and D1 sends them to the loop, as an
                    # ungrounded claim always goes.
                    yield from _stage("Pass 3a")
                    yield from progress.checkpoint(
                        knockout.removed_line(knock, "Pass 3a"), done=mark("Pass 3a"))
                else:
                    # A batch researches its own claims' entities (§104,
                    # OC2); one batch of every claim is the pass as before.
                    ask_3a = partial(_reground_input, pending="")

                    dropped_3a = []

                    def apply_3a(batch, grounding_json):
                        # SCOPED TO THE BATCH, like 6b to its batch (batch 220,
                        # #247): 3a is shown the factual claims and nothing
                        # else, so an entry naming another claim is dropped and
                        # traced rather than marking a claim grounded that
                        # gate D0 routed past grounding -- or one another batch
                        # answers for.
                        grounded = _ground_and_score(run, grounding_json, corpus,
                                                     scorer, scoring_knobs,
                                                     scholar, claims=batch)
                        dropped_note(
                            dropped_3a, batch, grounding_json, pass_id="Pass 3a",
                            every=factual_claims, scope="the factual claims",
                            asked="factual claim(s)",
                            why="Gate D0 routes every other claim past 3a/3b, so "
                                "grounding one would record a check gate D0 says "
                                "never ran.")
                        return grounded

                    unique_entities = sorted({e for c in factual_claims for e in c.entities})
                    grounded = yield from batched(
                        "Pass 3a", factual_claims, ask_3a, apply_3a,
                        model=critic_model, provider_name=critic_provider,
                        did="grounded", noun="factual claim(s)")
                    yield from progress.checkpoint(f"Pass 3a: grounded {grounded} of {len(factual_claims)} factual claim(s), across {len(unique_entities)} deduplicated entities.")
                    # ROADMAP_v3 §113 (WT5). What grounding could not read and
                    # claims cite, asked once; an answer that brings something
                    # grounds those claims again, and nothing else.
                    answered = _asked(run, wanted_sources.AFTER_GROUNDING)
                    pending = answered.get("pending") if answered else ""
                    if answered is None:
                        authorization, pending = yield from _ask_about_sources(
                            wanted_sources.AFTER_GROUNDING, run, corpus, ask,
                            unattended, authorization, supplied_folder, progress)
                        if _asked(run, wanted_sources.AFTER_GROUNDING) is not None:
                            progress.save_point(mark("D0"))
                    if pending:
                        # The claims the question named, as it named them: read
                        # now, a source the answer made readable would leave its
                        # claims out.
                        needing = set(_asked(run, wanted_sources.AFTER_GROUNDING)
                                      .get("citing") or ())
                        regrounded = [c for c in factual_claims if c.id in needing]
                        if regrounded:
                            regrounding_json = _parse_json_response((yield from _run_pass_with_json_retry("Pass 3a", told("Pass 3a", _reground_input(regrounded, pending)), critic_model, critic_provider, run.trace, authorization=authorization, corpus=corpus, pass_threads=run.pass_threads, claim_ids=[c.id for c in regrounded], effort=effort, activity=activity, **via("Pass 3a"))))
                            again = _ground_and_score(run, regrounding_json, corpus,
                                                      scorer, scoring_knobs, scholar,
                                                      claims=regrounded)
                            yield from progress.checkpoint(
                                f"Pass 3a: grounded {again} of {len(regrounded)} "
                                f"claim(s) again with what the answer brought.")
                    yield from progress.checkpoint(done=(kept := mark("Pass 3a")))
                    keep(kept)
                    for note in dropped_3a:
                        note()

            if not done("Pass 3b"):
                if removed("Pass 3b"):
                    # §115 (ME5): no claim carries a critique.
                    yield from _stage("Pass 3b")
                    yield from progress.checkpoint(
                        knockout.removed_line(knock, "Pass 3b"),
                        done=(kept := mark("Pass 3b")))
                    keep(kept)
                else:
                    # E13/#77. Two or more survivors: the claims were extracted
                    # from the UNION of the candidates, so the critic sees every
                    # candidate under the labels Pass 2 used -- a claim only
                    # candidate 3 asserted is checked against text that actually
                    # contains it, and contradictions ACROSS candidates are
                    # findable. Handing it bare `raw_response` (candidate 1)
                    # asked an ill-posed question: find conflicts within a text
                    # much of your input did not come from.
                    if len(run.candidates) >= 2:
                        source_text = "\n\n".join(
                            f"Candidate {entry['candidate']}:\n{entry['text']}"
                            for entry in run.candidates)
                    else:
                        source_text = f"Raw response:\n{run.raw_response}"

                    def ask_3b(batch):
                        if len(batch) == len(factual_claims):
                            return (source_text + "\n\nFactual claims with grounding:\n"
                                    + json.dumps([vars(c) for c in factual_claims]))
                        # §104 (OC3): a batch is checked against the run's other
                        # factual claims, by their words alone, so a
                        # contradiction across two batches is still found.
                        asked = {c.id for c in batch}
                        others = [c for c in factual_claims if c.id not in asked]
                        return (
                            source_text
                            + f"\n\nFactual claims with grounding -- answer for these "
                            f"{len(batch)}:\n{json.dumps([vars(c) for c in batch])}"
                            + f"\n\nThe run's other {len(others)} factual claims, to "
                            f"check the claims above against. Context only: return "
                            f"no entry for any of these:\n"
                            + json.dumps(claim_batches.context_listing(others)))

                    dropped_3b = []

                    def apply_3b(batch, critic_json):
                        # The same scope as 3a, for a stronger reason: a
                        # non-factual claim's score IS its capped critic
                        # component, so a severity landing on one moved its tier
                        # (measured, batch 220).
                        critiqued = _apply_critic(batch, critic_json)
                        dropped_note(
                            dropped_3b, batch, critic_json, pass_id="Pass 3b",
                            every=factual_claims, scope="the factual claims",
                            asked="factual claim(s)",
                            why="Gate D0 routes every other claim past 3a/3b, and "
                                "a severity on one would lower the score Pass 5 "
                                "gives it.")
                        return critiqued

                    critiqued = yield from batched(
                        "Pass 3b", factual_claims, ask_3b, apply_3b,
                        model=critic_model, provider_name=critic_provider,
                        did="critique applied to", noun="factual claim(s)")
                    yield from progress.checkpoint(f"Pass 3b: critique applied to {critiqued} of {len(factual_claims)} factual claim(s).", done=(kept := mark("Pass 3b")))
                    keep(kept)
                    for note in dropped_3b:
                        note()
        elif not done("Pass 3b"):
            # A stage, not a silence. "3a/3b did not run" is a fact about
            # the run's shape -- it means nothing was factual -- and a
            # panel that simply skipped from Pass 2 to Pass 3c would leave
            # the reader to infer it from an absence.
            yield from _stage("Pass 3a/3b")
            yield from progress.checkpoint("Pass 3a/3b: skipped -- no factual claims to ground or critique.", done=(kept := mark("Pass 3b")))
            keep(kept)

        # --- Pass 3c: completeness, independent of Pass 1's raw_response ---
        if not done("Pass 3c"):
            if removed("Pass 3c"):
                # §115 (ME5): no gaps were looked for, so Pass 4 is handed none.
                run.completeness = {}
                yield from _stage("Pass 3c")
                yield from progress.checkpoint(knockout.removed_line(knock, "Pass 3c"),
                                               done=(kept := mark("Pass 3c")))
                keep(kept)
            else:
                pass3c_input = f"Original query:\n{user_query}\n\nPreliminary plan:\n{json.dumps(run.plan)}"
                pass3c_input = tried("Pass 3c", told("Pass 3c", pass3c_input))
                if asked_lineage:
                    # §112 (LG4, LG21). What is around the papers the answer drew
                    # on, for the pass that asks what a complete one would need.
                    # It still sees nothing of the answer itself.
                    pass3c_input = _with_block(
                        run, "Pass 3c", pass3c_input,
                        lambda: lineage.completeness_input(run.lineage),
                        "citation lineage",
                        "" if scholar.enabled else ": scholar_lookup is off")
                run.completeness = _parse_json_response((yield from _run_pass_with_json_retry("Pass 3c", pass3c_input, model, provider_name, run.trace, authorization=authorization, corpus=corpus, pass_threads=run.pass_threads, effort=effort, activity=activity, **via("Pass 3c"))))
                yield from progress.checkpoint(
                    f"Pass 3c: coverage_score={run.completeness.get('coverage_score')}, "
                    f"{len(run.completeness.get('gaps', []))} gap(s) identified.",
                    done=(kept := mark("Pass 3c")))
                keep(kept)

        # --- Pass 4: assumption audit -- ALL claims, plus completeness ---
        if not done("Pass 4"):
            if removed("Pass 4"):
                # §115 (ME5): no claim is flagged for an assumption.
                run.assumptions = {}
                yield from _stage("Pass 4")
                yield from progress.checkpoint(knockout.removed_line(knock, "Pass 4"),
                                               done=mark("Pass 4"))
            else:
                def ask_4(batch):
                    if len(batch) == len(run.claims):
                        heading = "All claims"
                    else:
                        heading = (f"Claims -- {len(batch)} of this run's "
                                   f"{len(run.claims)}; the others are audited in "
                                   f"their own batches")
                    return (
                        f"Original query:\n{user_query}\n\n"
                        f"{heading}:\n{json.dumps([vars(c) for c in batch])}\n\n"
                        f"Completeness findings:\n{json.dumps(run.completeness)}"
                    )

                def apply_4(batch, answer):
                    # §104 (OC10). One batch of every claim is the answer as
                    # before. Several are folded together: the lists each batch
                    # found concatenated with exact repeats kept once, and the
                    # flags each batch gave its own claims -- a flag for a
                    # claim in another batch is dropped and traced, the rule
                    # every other batched pass follows.
                    if len(batch) == len(run.claims):
                        run.assumptions = claim_batches.merge_answers({}, answer)
                        return _apply_assumption_flags(batch, run.assumptions)
                    asked = {c.id for c in batch}
                    flags = answer.get("per_claim_flags") or {}
                    dropped_note(
                        dropped_4, batch, [{"claim_id": key} for key in flags],
                        pass_id="Pass 4", every=run.claims, scope="the claims",
                        asked="claim(s)", why="")
                    scoped = dict(answer)
                    scoped["per_claim_flags"] = {key: value for key, value in flags.items()
                                                 if key in asked}
                    run.assumptions = claim_batches.merge_answers(run.assumptions, scoped)
                    return _apply_assumption_flags(batch, scoped)

                dropped_4 = []
                if not (point is not None and point.answered("Pass 4")[0]):
                    run.assumptions = {}
                flagged_count = yield from batched(
                    "Pass 4", run.claims, ask_4, apply_4, model=model,
                    provider_name=provider_name, did="flags for",
                    noun="claim(s)")
                yield from progress.checkpoint(f"Pass 4: assumption audit complete, {flagged_count} of {len(run.claims)} claim(s) flagged.", done=mark("Pass 4"))
                for note in dropped_4:
                    note()

        # --- Pass 5: confidence tiering (0 LLM calls) ---
        if not done("Pass 5"):
            run_confidence_tiering(run, ensemble_n=effective_n,
                                   sources_scored=_sources_were_scored(run),
                                   weights=confidence_weights)
            yield from _stage("Pass 5")
            yield from _tier_events(run)
            yield from progress.checkpoint("Pass 5: confidence tiers assigned (pure code, zero LLM calls).", done=(kept := mark("Pass 5")))
            keep(kept)

        # --- D1 + the 6a/6b/D2 retry loop ---
        # ROADMAP_v3 §90 (A85). D1 also takes the claims most ensemble
        # candidates did not assert, whatever they scored: disagreement is
        # a reason to check a claim, and the loop is where claims are
        # checked. ENTRY ONLY -- `still_flagged` below reads the tier alone.
        # Who asserted a claim does not change when 6a rewrites it, so a
        # loop that kept a contested claim for being contested would hold
        # it to D2's cap for a reason no revision can change, which is the
        # defect the E8 penalty had (it was published UNVERIFIED then; since
        # §105 it would be published as having run out of rounds).
        if not done("D1"):
            flagged = [c for c in run.claims
                       if c.confidence_tier in FLAGGED_TIERS or is_contested(c)]
            contested = sum(1 for c in flagged if is_contested(c))
            yield from _stage("D1")
            if removed("Pass 6a"):
                # §115 (ME5): the loop is removed, so a flagged claim keeps
                # the tier Pass 5 gave it, as one that ran out of rounds
                # keeps the tier it earned (§105).
                yield from progress.checkpoint(
                    knockout.loop_removed_line(knock, len(flagged)),
                    done=mark("D1", batch=[]))
                flagged = []
            else:
                yield from progress.checkpoint(
                    f"D1: {len(flagged)} claim(s) flagged for revision"
                    + (f" ({contested} contested by the ensemble)" if contested else "")
                    + f", {len(run.claims) - len(flagged)} already clean.",
                    done=mark("D1", batch=flagged))
        elif done("Pass 6c"):
            flagged = []
        else:
            # §98: the batch the loop's next step works on, as the resume
            # point recorded it -- after D1, after a 6a, or after a round.
            flagged = list(point.flagged)

        # The round number, so a resume point inside the loop names its
        # round. A resume after 6a of round k re-enters round k at 6b; one
        # after a whole round starts the next.
        round_no = 0
        if point is not None and point.stage in ("Pass 6a", "Pass 6b"):
            round_no = point.round - (1 if point.stage == "Pass 6a" else 0)

        def recheck():
            """ROADMAP_v3 §111 (DG11, DG12). The conclusions that go through
            the loop once more, because a claim they name as a premise came
            out of it LOW or UNVERIFIED; [] for a run that does not look.

            ONCE A RUN, when no claim is left in the loop: a premise the loop
            repaired sends nothing back, and one it did not is given to 6a
            as it now stands. `run.rechecked` is what remembers it was done,
            and it is in the point saved here, with the batch, so a resume
            goes on with the round and does not look twice. A conclusion the
            round lowers stays in the loop under D2's cap like any other, and
            sends back none of the conclusions that rest on it."""
            if (run.rechecked is not None or done("Pass 6c")
                    or not (rechecks or trial == trial_arms.WITH_RECHECK)):
                return []
            run.rechecked = claim_graph.to_recheck(run.claims)
            authorization.pass_additions = additions()
            batch = [c for c in run.claims if c.id in run.rechecked]
            stage, last_round, _ = boundary
            yield from progress.checkpoint(
                claim_graph.recheck_line(run.rechecked),
                done=mark(stage, last_round, batch))
            return batch

        while flagged := flagged or (yield from recheck()):
            round_no += 1
            if not done("Pass 6a", round_no):
                # --- Pass 6a: every currently-flagged claim, in batches of
                # research_claims_per_call (§104, OC2): one call when they fit ---
                revised_now = []
                dropped_6a = []

                def ask_6a(batch):
                    by_id = resolve_by_id(run.claims)
                    return json.dumps([_revision_request(
                        c, [by_id[i] for i in (run.rechecked or {}).get(c.id, ())
                            if i in by_id],
                        confidence_weights) for c in batch])

                def apply_6a(batch, revisions):
                    reached = 0
                    for rev in revisions:
                        # Resolved WITHIN the batch, first-wins like
                        # PipelineRun.claim_by_id: 6a was only asked about
                        # this batch, and a revision naming a claim outside
                        # it would land on one already finished -- while
                        # carrying a retry_count this round did not
                        # increment, so the event below would report a stale
                        # attempt number.
                        claim = next((c for c in batch if c.id == rev["claim_id"]), None)
                        if claim:
                            reached += 1
                            claim.revision_text = rev["revised_text"]
                            revised_now.append(claim)
                    # The count shows that something was dropped, not why
                    # (#248). The comment on the loop bound is about the
                    # BOUND, which the round counter settled; a reader of the
                    # trace still needs to tell an omission from a
                    # misdirected revision.
                    dropped_note(
                        dropped_6a, batch, revisions, pass_id="Pass 6a",
                        every=flagged, scope="this round's batch",
                        asked="flagged claim(s)",
                        why="a revision to a claim D1 had already finished "
                            "with would replace its text without "
                            "re-validating it.")
                    return reached

                revised = yield from batched(
                    "Pass 6a", flagged, ask_6a, apply_6a, model=model,
                    provider_name=provider_name, round_no=round_no,
                    did="revised", noun="flagged claim(s)")

                # COUNT THE ROUND, NOT THE REVISION. The increment used to live
                # inside the loop below, so only a claim Pass 6a NAMED counted --
                # and 6a is one batched call across every flagged claim, which is
                # exactly the shape a model drops an item from. A claim it omitted
                # could never reach D2's cap, so `while flagged:` had no bound at
                # all: two model calls per round, for ever. An omission, an empty
                # list and an
                # unknown id are indistinguishable here -- the lookup returns None
                # and the `if claim:` skips in silence -- which is why the bound
                # cannot be data the model supplies.
                #
                # Counting the round makes D2's cap bound the loop by
                # construction, and since `flagged` only ever shrinks, every claim
                # still in it exhausts on the same round.
                # After EVERY batch, so a round counts once however many
                # batches it took -- and a resume part way through 6a counts
                # it here, once, after the batches left (§104, OC11).
                for claim in flagged:
                    claim.retry_count += 1

                for claim in revised_now:
                    # §22's "which claim, which attempt" -- emitted from the
                    # claim retry loop, which is the retry the section means.
                    # A JSON-parse retry is a different thing and reaches the
                    # consumer as a trace_line, via json_retry.py's own line.
                    yield PipelineEvent(kind="retry", claim_id=claim.id,
                                        attempt=claim.retry_count)
                # §98: 6a has changed the claims (their retry counts above all),
                # so this boundary is saved. A resume from here goes to 6b with
                # this batch rather than running 6a again and counting twice.
                yield from progress.checkpoint(f"Pass 6a: revised {revised} of {len(flagged)} claim(s) in this retry round.", done=mark("Pass 6a", round_no, flagged))
                for note in dropped_6a:
                    note()

            # --- Pass 6b: re-validate the revised subset only (batched, reuses Pass 5's code) ---
            def ask_6b(batch):
                return json.dumps([vars(c) for c in batch])

            def apply_6b(batch, revalidation):
                grounding_entries = revalidation.get("grounding", [])
                critic_entries = revalidation.get("critic", [])
                _ground_and_score(run, grounding_entries, corpus,
                                  scorer, scoring_knobs, scholar, claims=batch)
                _apply_critic(batch, critic_entries)
                scope, why = outside_scope(
                    batch, flagged, "this round's batch",
                    "applying an answer to a claim D1 had already finished "
                    "with would change its grounding without recomputing "
                    "its tier.")
                _note_entries_outside_the_batch(
                    run, batch, grounding_entries, critic_entries,
                    pass_id="Pass 6b", scope=scope,
                    asked="flagged claim(s)", why=why)
                return len(batch)

            # SCOPED TO `flagged`, ALL THREE OF THEM -- the ids validated
            # against, the claims the entries are applied to, and the
            # claims whose sources are rescored (§66 A26). 6a was already
            # resolved within the batch, with the reason written beside it
            # ("a revision naming a claim outside it would land on one
            # already finished"); 6b validated against every id in the run
            # and applied to every claim in it, while the re-tiering below
            # stayed narrow. So an entry naming a clean claim changed its
            # grounding and left its tier alone: driven, a HIGH claim
            # ended up `grounding_status='ungrounded'` with `sources=[]`
            # beside a breakdown still recording `source_count: 1` -- which
            # breaks B10's property that the breakdown alone lets a reader
            # recompute the score.
            yield from batched(
                "Pass 6b", flagged, ask_6b, apply_6b, model=critic_model,
                provider_name=critic_provider, round_no=round_no,
                did="re-validated", noun="flagged claim(s)")
            # 6b's own checkpoint below already reports an EFFECT -- how
            # many claims came out clean -- rather than what it was asked
            # about, so it needs no count from these two.
            # Pass 5's function again -- code, not a call. Scoped to THIS
            # round's batch: 6b is only asked about `flagged`, and re-tiering
            # the whole run once per round recomputes claims that are already
            # finished, from score data those rounds did not change.
            run_confidence_tiering(run, ensemble_n=effective_n, claims=flagged,
                                   sources_scored=_sources_were_scored(run),
                                   weights=confidence_weights)
            yield from _tier_events(run)

            still_flagged = [c for c in flagged if c.confidence_tier in FLAGGED_TIERS]
            yield from progress.checkpoint(f"Pass 6b: {len(flagged) - len(still_flagged)} claim(s) now clean, {len(still_flagged)} still flagged.")

            # --- D2: retry cap check (pure code) ---
            exhausted = [c for c in still_flagged if c.retry_count >= MAX_RETRIES]
            if exhausted:
                # ONCE per round, outside the per-claim loop. D2 is one
                # decision applied to every claim that ran out of retries;
                # emitting inside the loop would put a D2 row in the panel
                # per claim, so a round that exhausted six claims would
                # read as six separate stages.
                yield from _stage("D2")
            # §105 (XR1): no claim_tiered event here any more. D2 used to
            # change the tier, and the panel had to hear of it; it now
            # keeps the tier 6b scored, which _tier_events above has
            # already reported.
            for c in exhausted:
                _apply_fallback(c, confidence_weights)
                yield from progress.checkpoint(
                    f"D2: claim {c.id} exhausted retries ({c.retry_count}) "
                    f"-> kept {c.confidence_tier}, limited by "
                    f"{thin_evidence.reason(c, confidence_weights)}.")

            flagged = [c for c in still_flagged if c.retry_count < MAX_RETRIES]
            # §98: the round is over, D2 included. The point names the batch
            # the next round starts with, which may be none.
            yield from progress.checkpoint(done=(kept := mark("Pass 6b", round_no, flagged)))
            if not flagged:
                # §111 (DG14): the loop is over, before any round is added.
                keep(kept)

        # --- Pass 6c: annotate (templated, 0 LLM calls) ---
        if not done("Pass 6c"):
            for claim in run.claims:
                if claim.final_text is None:
                    claim.final_text = claim.revision_text or claim.text
                # §105 (XR2): no flagged claim reaches here without an
                # annotation. D1 takes every flagged claim into the loop,
                # and each leaves it clean or exhausted, which D2 annotates.
                if claim.annotation is None:
                    claim.annotation = f"[{claim.confidence_tier}]"
            yield from _stage("Pass 6c")
            yield from progress.checkpoint("Pass 6c: annotation complete (templated, zero LLM calls).", done=mark("Pass 6c"))

        # --- Merge (pure code) ---
        if not done("Merge"):
            yield from _stage("Merge")
            yield from progress.checkpoint(f"Merge: final claim set assembled -- {len(run.claims)} claim(s), {len(run.coverage_gaps)} coverage gap(s).", done=(kept := mark("Merge")))
            keep(kept)

        # --- Final synthesis ---
        if not done("Final synthesis"):
            if removed("Final synthesis"):
                # §115 (ME5): the report is the annotated draft, drawn below once
                # the run knows which sources it could not read.
                run.final_report = ""
                yield from _stage("Final synthesis")
                yield from progress.checkpoint(
                    knockout.removed_line(knock, "Final synthesis"),
                    done=mark("Final synthesis"))
            else:
                run.final_report = yield from _run_pass("Final synthesis", _with_outline(run, tried("Final synthesis", told("Final synthesis", _synthesis_input(run))), outlined), model, provider_name, authorization=authorization, corpus=corpus, trace=run.trace, pass_threads=run.pass_threads, effort=effort, activity=activity, **via("Final synthesis"))
                yield from progress.checkpoint("Final synthesis complete.", done=mark("Final synthesis"))

        # --- §20: review, consent, correct ---
        yield from _review_stage(run, progress, model, provider_name,
                                 authorization, review,
                                 enabled=subagent_review, effort=effort,
                                 activity=activity, outlined=outlined)

        # --- §113 (WT1): the sources it could not read (pure code) ---
        # Computed once here (after the review, which can alter claims) so both
        # the no-synthesis annotated draft and the closing section read it.
        run.wanted_sources = wanted_sources.record(
            corpus, run.claims, run.source_asks, authorization.supplied)

        # --- §105 (XR4): where the evidence is thin (pure code) ---
        # AFTER the review, which can change a claim's tier and regenerate
        # the report, and before the run is stored and announced, so every
        # shell's copy of the report has it: report.md and report.pdf, the
        # CLI's printout, the TUI's answer and /copy all read final_report.
        # The reviewer reads the report before this, the model's text alone.
        if removed("Final synthesis"):
            # §115 (ME5, §110 AD1): with no synthesis the annotated draft is
            # the report, marked with what the run could not read.
            run.final_report = annotated_draft.render(
                run, annotated_draft.NO_SYNTHESIS, confidence_weights)
        run.final_report = thin_evidence.with_section(
            run.final_report, run.claims, confidence_weights)

        # After the thin-evidence section, for the same reason it is where
        # it is: every shell's copy of the report then carries it.
        run.final_report = wanted_sources.with_section(
            run.final_report, run.wanted_sources["sources"])
        closing = wanted_sources.summary(run.wanted_sources["sources"])
        if closing:
            run.log(closing)

        # --- §112 (LG7, LG13, LG18): whether the run's papers are one
        # literature, the lines of work around them, and what the field
        # cites beyond them. Last, after the sources it could not read,
        # written from the record the Lineage stage kept.
        run.final_report = lineage.with_section(run.final_report, run.lineage)

        # --- ROADMAP_v4 §180 (FB8): the passes the second model answered ---
        run.final_report = append_section(
            run.final_report, second_passes.section(run.settings_history))
        for line in second_passes.lines(run.settings_history):
            run.log(line)

        # §108 (PW5): the run's total, last in its trace, shown like any
        # other line before the run is announced.
        progress.log_totals()
        yield from progress.checkpoint()
        update_pipeline_run(run.run_id, run, status="complete")
        yield PipelineEvent(kind="run_complete", run=run)
        return
    except GeneratorExit:
        # §108 (PW5). A shell that quits closes the run here, where no
        # `except Exception` reaches; the pass it stopped in has settled
        # its count on the way out, and the record keeps it.
        progress.save_usage()
        raise
    except Exception:
        # Persist the partial state before the exception propagates. The
        # update is best-effort: if storage itself is what failed, we must
        # not mask the original error, so a second failure here is logged
        # (via the real logger -- it reaches stderr through Python's
        # lastResort handler even before logging_setup is wired in) and the
        # original exception still re-raises. run.log() would be inert here:
        # the propagated exception carries no reference back to this local
        # `run`, and persistence already failed, so a trace entry would
        # never reach anywhere durable.
        try:
            # §108 (PW5): a failed run's total too, after the failed
            # pass's own line -- a failed run is the one whose cost is
            # most worth knowing.
            progress.log_totals()
            update_pipeline_run(run.run_id, run, status="failed")
        except Exception as persist_error:
            logger.error(
                f"Failed to persist failure state for run {run.run_id}: {persist_error}"
            )
        # The failed pass's line and the total, shown before the error
        # ends the run: the record has them already.
        yield from progress.emit()
        raise
    finally:
        run_settings.leave_attempt(previous_settings)
        usage_view.leave(tallying)
        write_settings_artifact(run.run_id)


def _pass2_input(run: PipelineRun, effective_n: int) -> str:
    """What Pass 2 extracts claims from: every surviving candidate under
    the label Pass 2 tags with, or the one response. A function rather than
    the inline string it was, because a resume at Pass 2 builds it from
    the restored run (ROADMAP_v3 §98) and two spellings of one input drift.
    `entry['candidate']` is the survivor's 1-based number, which is the
    label E11 requires."""
    if effective_n >= 2:
        return "\n\n".join(
            f"Candidate {entry['candidate']}:\n{entry['text']}"
            for entry in run.candidates)
    return f"Response to extract claims from:\n{run.raw_response}"
