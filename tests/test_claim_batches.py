"""
test_claim_batches.py

ROADMAP_v3 §104 (OC2, OC3, OC10-OC12): the JSON passes that answer for
claims -- 3a, 3b, 4, 6a and 6b -- take them `research_claims_per_call` at a
time, grouped by each claim's first entity, one batch after another; 3b sees
the run's other claims by id and text; Pass 4's lists are concatenated; a
batch the output ceiling cuts is asked again as two halves, once; and a
resume asks only for the claims a failed pass had not yet answered.

THE PIPELINE TESTS DRIVE THE REAL PIPELINE, as test_research_resume.py does:
the real loop, pass threads in the suite's fake storage, real run records.
Only the model is scripted. It reads which claims each call asks about from
the pass input and answers for exactly those, the same way every time -- so a
batched run and a run that asks about every claim at once must end with the
same claims, and the tests say so.

THE CLAIMS. Five factual claims and one synthesis claim, every factual claim
also naming the entity X, so that claims linked by ANY shared entity form one
group -- the shape measured on a stored 77-claim run, where it was 76 of 77.
At two claims a call, first-entity grouping gives Pass 3a [C1, C3], [C2, C5]
and [C4]. C2, C4 and C5 come back ungrounded, so gate D1 flags three claims
and the 6a/6b loop batches them too ([C2, C5], [C4]).
"""

import json
from types import SimpleNamespace
from uuid import UUID

import pytest

import config
import prompts.system_prompts as system_prompts
from core.client import ModelResponse, StreamToken
from core.reasoning import claim_batches, orchestrator, resume
from core.reasoning.base import Claim
from core.reasoning.json_retry import CutOffAnswer
from core.reasoning.pipeline_storage import load_pipeline_run

STRONG = "https://www.nature.com/articles/batch-test"
QUOTE = "the passage that supports it"
PAGE = ("Background prose about the subject. " * 12) + QUOTE + "." + (
    " Further prose follows here." * 12)

FACTUAL = ["C1", "C2", "C3", "C4", "C5"]
UNGROUNDED = {"C2", "C4", "C5"}
_DECODER = json.JSONDecoder()


def _claim(cid, *entities, kind="factual", text=None):
    return Claim(id=cid, text=text or f"{cid} is said.", type=kind,
                 entities=list(entities))


# ===========================================================================
# ---- The batches, as pure code ---------------------------------------------
# ===========================================================================

class TestTheBatches:

    def test_a_list_within_the_limit_is_one_batch_of_the_same_claims(self):
        claims = [_claim("a", "X"), _claim("b", "Y"), _claim("c", "X")]
        assert claim_batches.batches(claims, 3) == [claims]
        assert claim_batches.batches(claims, 20)[0][1] is claims[1]

    @pytest.mark.parametrize("off", [0, None, -1])
    def test_zero_asks_about_every_claim_at_once(self, off):
        claims = [_claim(str(i), f"E{i}") for i in range(30)]
        assert claim_batches.batches(claims, off) == [claims]

    def test_nothing_is_no_batch(self):
        assert claim_batches.batches([], 20) == []

    def test_claims_that_name_an_entity_first_share_a_batch(self):
        claims = [_claim("1", "A", "X"), _claim("2", "B", "X"),
                  _claim("3", "A"), _claim("4", "C", "X"), _claim("5", "B")]
        got = [[c.id for c in b] for b in claim_batches.batches(claims, 2)]
        assert got == [["1", "3"], ["2", "5"], ["4"]]

    def test_shared_secondary_entities_do_not_make_one_batch_of_everything(self):
        """Every claim also names "hub": grouped by ANY shared entity they
        would be one group, which is no batching at all."""
        claims = [_claim(f"c{i}", f"E{i % 9}", "hub") for i in range(77)]
        out = claim_batches.batches(claims, 20)
        assert len(out) >= 4
        assert all(len(b) <= 20 for b in out)

    def test_every_claim_lands_in_exactly_one_batch(self):
        claims = [_claim(f"c{i}", f"E{(i * 7) % 5}", "hub") for i in range(53)]
        out = claim_batches.batches(claims, 6)
        ids = [c.id for b in out for c in b]
        assert sorted(ids) == sorted(c.id for c in claims)
        assert len(ids) == len(set(ids))

    def test_groups_are_packed_whole_in_the_order_they_first_appear(self):
        claims = [_claim("1", "A"), _claim("2", "B"), _claim("3", "B"),
                  _claim("4", "A"), _claim("5", "C"), _claim("6", "C"),
                  _claim("7", "C")]
        got = [[c.id for c in b] for b in claim_batches.batches(claims, 3)]
        # A (2) fits; B (2) would make 4, so it starts the next batch; C (3)
        # would make 5, so it starts the next.
        assert got == [["1", "4"], ["2", "3"], ["5", "6", "7"]]

    def test_a_group_over_the_limit_is_cut_and_its_last_piece_stays_open(self):
        claims = [_claim(f"a{i}", "A") for i in range(5)] + [_claim("b", "B")]
        got = [[c.id for c in b] for b in claim_batches.batches(claims, 2)]
        assert got == [["a0", "a1"], ["a2", "a3"], ["a4", "b"]]

    def test_two_spellings_of_one_entity_group_together(self):
        claims = [_claim("1", "KDA"), _claim("2", "Q"), _claim("3", " kda "),
                  _claim("4", "R"), _claim("5", "S")]
        got = [[c.id for c in b] for b in claim_batches.batches(claims, 2)]
        assert ["1", "3"] in got

    def test_claims_naming_no_entity_group_with_each_other(self):
        claims = [_claim("1"), _claim("2", "A"), _claim("3"), _claim("4", "B")]
        got = [[c.id for c in b] for b in claim_batches.batches(claims, 2)]
        assert ["1", "3"] in got

    def test_a_cut_batch_halves_with_the_odd_claim_first(self):
        assert claim_batches.halves([1, 2, 3, 4, 5]) == ([1, 2, 3], [4, 5])
        assert claim_batches.halves([1, 2]) == ([1], [2])

    def test_the_context_is_each_claim_s_id_and_words_only(self):
        claim = _claim("C9", "A", text="Nine is said.")
        claim.grounding_status = "grounded"
        claim.grounding_sources = [{"url": STRONG}]
        assert claim_batches.context_listing([claim]) == [
            {"id": "C9", "text": "Nine is said."}]


class TestMergingPassFour:

    def test_lists_are_joined_in_order_and_an_exact_repeat_is_kept_once(self):
        first = {"hidden_premises": ["shared", "one"], "per_claim_flags": {}}
        second = {"hidden_premises": ["two", "shared", {"k": 1}]}
        third = {"hidden_premises": [{"k": 1}, "One"]}
        merged = claim_batches.merge_answers(
            claim_batches.merge_answers(first, second), third)
        assert merged["hidden_premises"] == ["shared", "one", "two", {"k": 1},
                                             "One"]

    def test_each_batch_s_flags_are_kept_and_the_first_answer_wins(self):
        merged = claim_batches.merge_answers(
            {"per_claim_flags": {"C1": ["a"]}},
            {"per_claim_flags": {"C2": ["b"], "C1": ["late"]}})
        assert merged["per_claim_flags"] == {"C1": ["a"], "C2": ["b"]}

    def test_neither_answer_is_changed(self):
        first = {"hidden_premises": ["x"], "per_claim_flags": {"C1": []}}
        second = {"hidden_premises": ["y"], "per_claim_flags": {"C2": []}}
        claim_batches.merge_answers(first, second)
        assert first == {"hidden_premises": ["x"], "per_claim_flags": {"C1": []}}
        assert second == {"hidden_premises": ["y"], "per_claim_flags": {"C2": []}}

    def test_merging_into_nothing_is_a_copy_of_the_answer(self):
        answer = {"hidden_premises": ["x"], "per_claim_flags": {"C1": ["f"]},
                  "note": "kept"}
        merged = claim_batches.merge_answers({}, answer)
        assert merged == answer
        assert merged["hidden_premises"] is not answer["hidden_premises"]


# ===========================================================================
# ---- The real pipeline, scripted model ------------------------------------
# ===========================================================================

def _source(url=STRONG):
    return {"url": url, "quote": QUOTE, "similarity_score": 0.9,
            "authority_adjustment": 0.0, "authority_reason": ""}


def _list_after(text, marker):
    """The JSON list that follows `marker`'s heading line."""
    start = text.index(":\n", text.index(marker)) + 2
    value, _end = _DECODER.raw_decode(text, start)
    return value


def asked(pass_id, text):
    """The claim ids one call of `pass_id` asks about, read from its input
    as a model would read them."""
    if pass_id == "Pass 3a":
        return [c["id"] for c in _list_after(text, "Factual claims")]
    if pass_id == "Pass 3b":
        return [c["id"] for c in
                _list_after(text, "Factual claims with grounding")]
    if pass_id == "Pass 4":
        marker = "All claims" if "All claims:\n" in text else "Claims -- "
        return [c["id"] for c in _list_after(text, marker)]
    if pass_id == "Pass 6a":
        return [e["claim"]["id"] for e in json.loads(text)]
    if pass_id == "Pass 6b":
        return [c["id"] for c in json.loads(text)]
    return []


def answer(pass_id, text, extra=None):
    """What a well-behaved model answers, for exactly the claims asked."""
    ids = asked(pass_id, text)
    if pass_id == "Pass 0":
        return json.dumps({"key_entities_or_subjects": ["A", "B", "C"],
                           "outline": ["a"]})
    if pass_id == "Pass 1":
        return "Five things are said, and together they suggest a sixth."
    if pass_id == "Pass 2":
        entities = {"C1": ["A", "X"], "C2": ["B", "X"], "C3": ["A", "X"],
                    "C4": ["C", "X"], "C5": ["B", "X"]}
        return json.dumps(
            [{"id": cid, "text": f"{cid} is said.", "type": "factual",
              "entities": entities[cid]} for cid in FACTUAL]
            + [{"id": "C6", "text": "Together they suggest a sixth.",
                "type": "synthesis", "entities": []}])
    if pass_id == "Pass 3a":
        return json.dumps([
            {"claim_id": i,
             "sources": [] if i in UNGROUNDED else [_source()],
             "status": "ungrounded" if i in UNGROUNDED else "grounded"}
            for i in ids])
    if pass_id == "Pass 3b":
        return json.dumps([{"claim_id": i, "fallacies": [],
                            "contradictions": [],
                            "severity": 0.1 * FACTUAL.index(i)} for i in ids])
    if pass_id == "Pass 3c":
        return json.dumps({"coverage_score": 0.9, "gaps": []})
    if pass_id == "Pass 4":
        if extra == "lists":
            stray = {} if "C3" in ids else {"C3": ["stray"]}
            return json.dumps({
                "hidden_premises": ["shared premise",
                                    f"premise for {','.join(ids)}"],
                "per_claim_flags": {**{i: [f"flag {i}"] for i in ids},
                                    **stray}})
        return json.dumps({"per_claim_flags": {}})
    if pass_id == "Pass 6a":
        return json.dumps([{"claim_id": i, "revised_text": f"{i}, revised."}
                           for i in ids])
    if pass_id == "Pass 6b":
        return json.dumps({
            "grounding": [{"claim_id": i, "sources": [_source()],
                           "status": "grounded"} for i in ids],
            "critic": [{"claim_id": i, "fallacies": [], "contradictions": [],
                        "severity": 0.0} for i in ids]})
    if pass_id == "Final synthesis":
        return "The report."
    raise AssertionError(f"no scripted answer for {pass_id!r}")


def _first_user(messages):
    return next(m["content"] for m in messages if m.get("role") == "user")


class Model:
    """The scripted provider.

    `calls` records (pass_id, ids asked, input) for every call. `broken[p] =
    n` makes every call of pass p after its first n raise, as a provider
    that is down does. `cut[p]` is a predicate on the ids asked: a call it
    accepts is cut at the output ceiling, halfway through its answer --
    `"thinking"` instead cuts it with no text at all. `extra[p]` picks an
    alternative answer."""

    def __init__(self):
        self.calls = []
        self.broken = {}
        self.cut = {}
        self.cut_as = "length"
        self.cut_style = "text"
        self.extra = {}

    def __call__(self, client, provider_name, model, messages, system_prompt,
                 tool_schemas, temperature=None, effort=None):
        pass_id = system_prompt[2:-2]
        text = _first_user(messages)
        ids = asked(pass_id, text)
        self.calls.append((pass_id, ids, text))
        seen = sum(1 for p, _i, _t in self.calls if p == pass_id)
        if pass_id in self.broken and seen > self.broken[pass_id]:
            raise RuntimeError(f"{pass_id}: the provider is down")
        reply = answer(pass_id, text, self.extra.get(pass_id))
        cut = self.cut.get(pass_id)
        if cut is not None and cut(ids):
            partial = "" if self.cut_style == "thinking" else reply[:len(reply) // 2]
            response = ModelResponse(
                text=partial, usage={"input_tokens": 1, "output_tokens": 1},
                finish_reason=self.cut_as)
            if partial:
                yield StreamToken(text_delta=partial)
            yield StreamToken(final_response=response)
            return
        response = ModelResponse(text=reply,
                                 usage={"input_tokens": 1, "output_tokens": 1})
        yield StreamToken(text_delta=reply)
        yield StreamToken(final_response=response)

    def asked_by(self, pass_id):
        return [ids for p, ids, _t in self.calls if p == pass_id]

    def inputs(self):
        return [(p, t) for p, _i, t in self.calls]


@pytest.fixture
def harness(mocker, fake_storage, tmp_path, monkeypatch):
    """The pipeline on the real loop with the scripted Model, at two claims
    a call unless a test says otherwise. `drive()` runs it."""
    mocker.patch("core.loop.api_initialization", return_value=object())
    mocker.patch.object(config, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr(config, "RESEARCH_CLAIMS_PER_CALL", 2)
    mocker.patch.object(system_prompts, "pass_prompt",
                        side_effect=lambda pass_id, *a, **k: f"[[{pass_id}]]")
    model = Model()
    mocker.patch("core.loop.call_model_stream", side_effect=model)
    mocker.patch("core.loop.registry.dispatch",
                 side_effect=lambda name, params, *a, **k: {
                     "url": params.get("url"), "content": PAGE})
    mocker.patch("core.loop.registry.url_question", return_value=None)
    saved = []
    real_save = orchestrator._save_resume_point

    def save(run_id, point):
        saved.append(json.loads(json.dumps(point, default=str)))
        return real_save(run_id, point)

    mocker.patch.object(orchestrator, "_save_resume_point", side_effect=save)

    def drive(resume_id=None):
        events, error = [], None
        stream = orchestrator.stream_deep_research_pipeline(
            user_query="What is said, and what follows?", model="m",
            provider_name="TESTV1", resume=resume_id)
        try:
            for event in stream:
                events.append(event)
        except Exception as exc:  # noqa: BLE001 -- the outcome under test
            error = exc
        started = next((e.text for e in events if e.kind == "run_started"),
                       None)
        return SimpleNamespace(
            events=events, error=error,
            run_id=UUID(started) if started else None,
            run=next((e.run for e in events if e.kind == "run_complete"),
                     None))

    return SimpleNamespace(drive=drive, model=model, saved=saved,
                           per_call=lambda n: monkeypatch.setattr(
                               config, "RESEARCH_CLAIMS_PER_CALL", n))


def _outcome(run):
    """Everything a run's result is made of, without the trace."""
    claims = [
        (c.id, c.text, c.type, c.grounding_status, c.confidence_tier,
         c.retry_count, c.revision_text, c.final_text, c.annotation,
         c.assumption_flags, c.critic_severity,
         [(s.get("url"), s.get("quote_verified")) for s in c.grounding_sources])
        for c in run.claims]
    return claims, run.final_report, run.assumptions


def _entries(run_id, pass_id):
    return [e for e in load_pipeline_run(run_id)["pass_threads"]
            if e["pass"] == pass_id]


def _first_line(run, prefix):
    return next(line for line in run.trace if line.startswith(prefix))


BATCHED = ["Pass 3a", "Pass 3b", "Pass 4", "Pass 6a", "Pass 6b"]


class TestEachPassAsksABatchAtATime:

    def test_every_batched_pass_asks_about_at_most_the_limit(self, harness):
        run = harness.drive()
        assert run.error is None, run.error
        for pass_id in BATCHED:
            batches = harness.model.asked_by(pass_id)
            assert len(batches) >= 2, (pass_id, batches)
            assert all(len(b) <= 2 for b in batches), (pass_id, batches)

    def test_each_claim_is_asked_about_once_per_pass(self, harness):
        harness.drive()
        expected = {"Pass 3a": FACTUAL, "Pass 3b": FACTUAL,
                    "Pass 4": FACTUAL + ["C6"],
                    "Pass 6a": ["C2", "C4", "C5"], "Pass 6b": ["C2", "C4", "C5"]}
        for pass_id, ids in expected.items():
            got = [i for b in harness.model.asked_by(pass_id) for i in b]
            assert sorted(got) == sorted(ids), (pass_id, got)

    def test_a_claim_shares_a_batch_with_those_naming_its_entity_first(self, harness):
        """Every claim also names X, so a grouping by any shared entity
        would be one batch of all five."""
        harness.drive()
        assert harness.model.asked_by("Pass 3a") == [["C1", "C3"],
                                                     ["C2", "C5"], ["C4"]]

    def test_the_batches_run_one_after_another(self, harness):
        """OC12: a batch's call starts after the one before it returned --
        every call of a pass is adjacent in the model's log."""
        harness.drive()
        order = [p for p, _i, _t in harness.model.calls]
        for pass_id in ("Pass 3a", "Pass 3b", "Pass 4"):
            where = [i for i, p in enumerate(order) if p == pass_id]
            assert where == list(range(where[0], where[0] + len(where)))

    def test_the_run_ends_as_one_call_per_pass_would_end_it(self, harness):
        batched = harness.drive()
        harness.per_call(0)
        whole = harness.drive()
        assert batched.error is None and whole.error is None
        assert all(len(harness.model.asked_by(p)) >= 1 for p in BATCHED)
        assert _outcome(batched.run) == _outcome(whole.run)

    def test_a_round_is_counted_once_however_many_batches_it_took(self, harness):
        run = harness.drive()
        flagged = {c.id: c.retry_count for c in run.run.claims
                   if c.id in UNGROUNDED}
        assert flagged == {"C2": 1, "C4": 1, "C5": 1}

    def test_the_trace_says_how_a_pass_was_split(self, harness):
        run = harness.drive()
        assert ("Pass 3a takes its 5 factual claim(s) in 3 batches of up to 2 "
                "(research_claims_per_call), each claim with the others that "
                "name the same entity first.") in run.run.trace
        assert "Pass 3a, batch 2 of 3: grounded 2 of 2 factual claim(s)." in run.run.trace

    def test_the_pass_s_first_line_is_still_its_result(self, harness):
        """A batch's line begins `Pass 3a,` -- never `Pass 3a:`, which every
        reader of a trace by prefix takes for the pass's result."""
        run = harness.drive()
        assert _first_line(run.run, "Pass 3a:") == (
            "Pass 3a: grounded 5 of 5 factual claim(s), across 4 deduplicated "
            "entities.")
        assert _first_line(run.run, "Pass 4:").startswith(
            "Pass 4: assumption audit complete")

    def test_each_batch_ends_on_a_save_point_naming_what_it_answered(self, harness):
        run = harness.drive()
        during = [p for p in harness.saved
                  if (p.get("in_progress") or {}).get("pass") == "Pass 3a"]
        assert [p["in_progress"]["answered"] for p in during][:3] == [
            ["C1", "C3"], ["C1", "C3", "C2", "C5"],
            ["C1", "C3", "C2", "C5", "C4"]]
        # A point saved under D0 after the batches -- §113's question about
        # sources is one -- carries them all, so a resume grounds none again.
        assert all(len(p["in_progress"]["answered"]) == 5 for p in during[3:])
        # The stage is still the last one COMPLETED: 3a ends on its own point.
        assert {p["stage"] for p in during} == {"D0"}
        assert all(p["version"] == resume.RESUME_VERSION == 2 for p in harness.saved)
        end = next(p for p in harness.saved if p["stage"] == "Pass 3a")
        assert end["in_progress"] is None
        assert run.error is None

    def test_a_batch_s_thread_names_its_claims(self, harness):
        run = harness.drive()
        assert [e.get("claims") for e in _entries(run.run_id, "Pass 3a")] == [
            ["C1", "C3"], ["C2", "C5"], ["C4"]]

    def test_the_run_records_the_number_it_used(self, harness, tmp_path):
        run = harness.drive()
        settings = json.loads((tmp_path / str(run.run_id) / "run_settings.json")
                              .read_text(encoding="utf-8"))
        limits = settings["attempts"][0]["settings"]["limits"]
        assert limits["research_claims_per_call"] == 2


class TestWithinTheLimitNothingChanges:

    @pytest.mark.parametrize("per_call", [6, 20])
    def test_every_pass_asks_exactly_what_it_asked_before(self, harness, per_call):
        harness.per_call(0)
        before = harness.drive()
        inputs_before = harness.model.inputs()
        points_before = [(p["stage"], p["round"]) for p in harness.saved]
        harness.model.calls.clear()
        harness.saved.clear()
        harness.per_call(per_call)
        after = harness.drive()

        assert harness.model.inputs() == inputs_before
        assert [(p["stage"], p["round"]) for p in harness.saved] == points_before
        assert not any(p.get("in_progress") for p in harness.saved)
        assert all("claims" not in e and "halved" not in e
                   for e in load_pipeline_run(after.run_id)["pass_threads"])
        assert not any(" batch" in line or " takes its " in line
                       for line in after.run.trace)
        assert _outcome(after.run) == _outcome(before.run)


class TestPassThreeBSeesTheOtherClaims:

    def test_a_batch_is_shown_the_others_by_id_and_words_alone(self, harness):
        harness.drive()
        (_p, ids, text), *_ = [c for c in harness.model.calls if c[0] == "Pass 3b"]
        assert ids == ["C1", "C3"]
        others = _list_after(text, "The run's other")
        assert others == [{"id": i, "text": f"{i} is said."}
                          for i in ("C2", "C4", "C5")]
        assert "Context only: return no entry for any of these" in text

    def test_an_answer_about_another_batch_s_claim_is_dropped_and_traced(
            self, harness, mocker):
        real = answer

        def leaky(pass_id, text, extra=None):
            reply = real(pass_id, text, extra)
            if pass_id == "Pass 3b" and "C2" in asked(pass_id, text):
                entries = json.loads(reply)
                entries.append({"claim_id": "C3", "fallacies": [],
                                "contradictions": [], "severity": 0.95})
                return json.dumps(entries)
            return reply

        mocker.patch(f"{__name__}.answer", side_effect=leaky)
        run = harness.drive()
        # C3 was answered in the batch before (0.2); the later batch's word
        # about it lands on nothing.
        c3 = next(c for c in run.run.claims if c.id == "C3")
        assert c3.critic_severity == pytest.approx(0.2)
        line = next(entry for entry in run.run.trace
                    if "outside its batch" in entry)
        assert line.startswith("Pass 3b: 1 claim id(s) in the response name a "
                               "claim outside its batch of the factual claims "
                               "('C3') -- dropped.")
        assert _first_line(run.run, "Pass 3b:").startswith(
            "Pass 3b: critique applied to 5 of 5")


class TestPassFourFoldsItsBatches:

    def test_its_lists_are_joined_and_an_exact_repeat_kept_once(self, harness):
        harness.model.extra["Pass 4"] = "lists"
        run = harness.drive()
        assert run.run.assumptions["hidden_premises"] == [
            "shared premise", "premise for C1,C3", "premise for C2,C5",
            "premise for C4,C6"]

    def test_each_claim_keeps_the_flags_its_own_batch_gave_it(self, harness):
        harness.model.extra["Pass 4"] = "lists"
        run = harness.drive()
        flags = {c.id: c.assumption_flags for c in run.run.claims}
        assert flags == {i: [f"flag {i}"] for i in FACTUAL + ["C6"]}
        assert "stray" not in json.dumps(run.run.assumptions)
        assert any("Pass 4: 1 claim id(s) in the response name a claim outside "
                   "its batch of the claims ('C3') -- dropped." in line
                   for line in run.run.trace)
        assert _first_line(run.run, "Pass 4:") == (
            "Pass 4: assumption audit complete, 6 of 6 claim(s) flagged.")


class TestACutBatchIsAskedAgainInHalves:

    def test_the_halves_answer_and_the_run_ends_as_an_uncut_one(self, harness):
        harness.per_call(0)
        whole = harness.drive()
        harness.per_call(2)
        harness.model.calls.clear()
        harness.model.cut["Pass 3a"] = lambda ids: len(ids) > 1
        run = harness.drive()

        assert run.error is None, run.error
        assert harness.model.asked_by("Pass 3a") == [
            ["C1", "C3"], ["C1"], ["C3"], ["C2", "C5"], ["C2"], ["C5"], ["C4"]]
        assert _outcome(run.run) == _outcome(whole.run)
        assert ("Pass 3a, batch 1 of 3: its 2 factual claim(s) were cut off at "
                "the output ceiling, so they are asked again as two halves of "
                "1 and 1.") in run.run.trace
        assert not any(e.kind == "pass_failed" for e in run.events)
        halves = [e for e in _entries(run.run_id, "Pass 3a") if e.get("halved")]
        assert [e["claims"] for e in halves] == [["C1"], ["C3"], ["C2"], ["C5"]]

    def test_a_reply_that_spent_the_ceiling_thinking_is_halved_too(self, harness):
        harness.model.cut["Pass 4"] = lambda ids: len(ids) > 1
        harness.model.cut_style = "thinking"
        run = harness.drive()
        assert run.error is None, run.error
        assert harness.model.asked_by("Pass 4")[:3] == [["C1", "C3"], ["C1"], ["C3"]]

    def test_a_half_that_is_cut_fails_the_pass_naming_the_ceiling(self, harness):
        harness.model.cut["Pass 3b"] = lambda ids: True
        run = harness.drive()
        assert isinstance(run.error, CutOffAnswer)
        assert "Raise max_tokens in config.yaml first." in str(run.error)
        assert harness.model.asked_by("Pass 3b") == [["C1", "C3"], ["C1"]]

    def test_with_batching_off_a_cut_fails_at_once_as_before(self, harness):
        harness.per_call(0)
        harness.model.cut["Pass 3a"] = lambda ids: True
        run = harness.drive()
        assert isinstance(run.error, CutOffAnswer)
        assert harness.model.asked_by("Pass 3a") == [FACTUAL]
        assert not any("halves" in line for line in
                       load_pipeline_run(run.run_id)["trace"])

    def test_one_claim_cannot_be_halved_and_fails_as_before(self, harness):
        harness.model.cut["Pass 3a"] = lambda ids: ids == ["C4"]
        run = harness.drive()
        assert isinstance(run.error, CutOffAnswer)
        assert harness.model.asked_by("Pass 3a")[-1] == ["C4"]

    def test_the_cut_with_no_text_is_a_cut_off_answer(self):
        response = SimpleNamespace(stop_reason="max_tokens", text="",
                                   ceiling=None, turn_billed_tokens=None)
        with pytest.raises(CutOffAnswer, match="ended on 'max_tokens' with no text"):
            orchestrator._check_not_truncated("Pass 4", response, [],
                                              json_answer=True)
        assert issubclass(CutOffAnswer, ValueError)


# ===========================================================================
# ---- A resume asks only for what was left ----------------------------------
# ===========================================================================

def _break_and_resume(harness, pass_id, after_calls=1):
    """A baseline run, the same run broken at `pass_id`'s call number
    `after_calls + 1`, then a resume with the model mended."""
    baseline = harness.drive()
    assert baseline.error is None, baseline.error
    harness.model.calls.clear()
    harness.model.broken[pass_id] = after_calls
    failed = harness.drive()
    assert failed.error is not None, f"breaking {pass_id} did not fail the run"
    asked_before = harness.model.asked_by(pass_id)
    failed_entries = _entries(failed.run_id, pass_id)
    harness.model.broken.clear()
    harness.model.calls.clear()
    resumed = harness.drive(resume_id=failed.run_id)
    return SimpleNamespace(baseline=baseline, failed=failed, resumed=resumed,
                           asked_before=asked_before,
                           failed_entries=failed_entries)


class TestAResumeAsksOnlyForWhatWasLeft:

    @pytest.mark.parametrize("pass_id", BATCHED)
    def test_a_failed_batch_resumes_alone_and_the_run_ends_as_unbroken(
            self, harness, pass_id):
        r = _break_and_resume(harness, pass_id)

        assert r.resumed.error is None, r.resumed.error
        first_batch, failed_batch = r.asked_before[0], r.asked_before[1]
        resumed_batches = harness.model.asked_by(pass_id)
        # The batch that finished is not asked again; the failed one is
        # asked first, about exactly the claims it was asked about.
        assert resumed_batches[0] == failed_batch
        assert not set(first_batch) & {i for b in resumed_batches for i in b}
        # ...in the thread it failed in: no thread is added for it.
        failed_thread = r.failed_entries[1]["thread_id"]
        now = [e["thread_id"] for e in _entries(r.failed.run_id, pass_id)]
        assert now[:2] == [e["thread_id"] for e in r.failed_entries[:2]]
        assert now.count(failed_thread) == 1
        assert len(now) == len(_entries(r.baseline.run_id, pass_id))
        assert _outcome(r.resumed.run) == _outcome(r.baseline.run)

    def test_the_resume_says_how_much_was_answered(self, harness):
        r = _break_and_resume(harness, "Pass 3a")
        assert ("Pass 3a resumes with 2 of its 5 factual claim(s) answered "
                "before it stopped, and asks about the 3 left.") in r.resumed.run.trace

    def test_a_changed_limit_asks_the_failed_batch_as_it_was_asked(self, harness):
        baseline = harness.drive()
        harness.model.calls.clear()
        harness.model.broken["Pass 3a"] = 1
        failed = harness.drive()
        harness.model.broken.clear()
        harness.model.calls.clear()
        harness.per_call(0)
        resumed = harness.drive(resume_id=failed.run_id)

        assert resumed.error is None, resumed.error
        assert harness.model.asked_by("Pass 3a") == [["C2", "C5"], ["C4"]]
        assert _outcome(resumed.run) == _outcome(baseline.run)

    def test_a_failed_half_resumes_as_that_half(self, harness):
        harness.model.cut["Pass 3a"] = lambda ids: len(ids) > 1
        harness.model.broken["Pass 3a"] = 1   # the batch is cut, its first half fails
        failed = harness.drive()
        assert failed.error is not None
        harness.model.broken.clear()
        harness.model.calls.clear()
        resumed = harness.drive(resume_id=failed.run_id)

        assert resumed.error is None, resumed.error
        # The half alone, in its thread, and never C1 again. The claims left
        # are batched afresh by first entity -- [C2, C5], then [C3, C4] --
        # and, the model still cutting every pair, each is halved.
        assert harness.model.asked_by("Pass 3a") == [
            ["C1"], ["C2", "C5"], ["C2"], ["C5"], ["C3", "C4"], ["C3"], ["C4"]]

    def test_a_resumed_half_that_is_cut_again_is_not_halved_again(self, harness):
        harness.per_call(4)
        harness.model.cut["Pass 4"] = lambda ids: len(ids) > 2
        harness.model.broken["Pass 4"] = 1   # the four are cut, the first half fails
        failed = harness.drive()
        assert failed.error is not None
        first_half = harness.model.asked_by("Pass 4")[1]
        assert len(first_half) == 2
        harness.model.broken.clear()
        harness.model.calls.clear()
        harness.model.cut["Pass 4"] = lambda ids: True
        resumed = harness.drive(resume_id=failed.run_id)

        assert isinstance(resumed.error, CutOffAnswer)
        assert harness.model.asked_by("Pass 4") == [first_half]


class TestTheResumePoint:

    def _record(self, point):
        return {"id": "11111111-1111-1111-1111-111111111111",
                "user_query": "q", "trace": [], "pass_threads": [],
                "claims": [], "resume": point}

    def _point(self, **changes):
        from core.reasoning.base import PipelineRun
        point = resume.snapshot(PipelineRun(user_query="q"), None)
        point.update(changes)
        return point

    def test_a_version_one_point_is_still_read(self):
        point = self._point(version=1)
        point.pop("in_progress")
        got = resume._from_point(self._record(point), point)
        assert got.in_progress is None
        assert got.answered("Pass 3a") == ([], 0)

    def test_a_point_from_a_newer_build_is_refused_naming_both_versions(self):
        point = self._point(version=3)
        with pytest.raises(resume.ResumeRefused,
                           match="this build reads versions 1 and 2"):
            resume._from_point(self._record(point), point)

    def test_the_claims_answered_are_read_for_their_pass_and_round_only(self):
        work = {"pass": "Pass 6a", "round": 2, "answered": ["C2"], "applied": 1}
        point = self._point(in_progress=work)
        got = resume._from_point(self._record(point), point)
        assert got.answered("Pass 6a", 2) == (["C2"], 1)
        assert got.answered("Pass 6a", 1) == ([], 0)
        assert got.answered("Pass 6b", 2) == ([], 0)

    @pytest.mark.parametrize("bad", [
        "Pass 3a", {"answered": ["C1"]}, {"pass": "Pass 3a"},
        {"pass": "Pass 3a", "answered": "C1"},
        {"pass": "Pass 3a", "answered": ["C1"], "round": "two"}])
    def test_a_shape_this_build_did_not_write_is_no_pass_part_way(self, bad):
        point = self._point(in_progress=bad)
        got = resume._from_point(self._record(point), point)
        assert got.in_progress is None

    def test_the_failed_batch_is_named_without_taking_its_thread(self):
        point = resume.ResumePoint(
            run=None, pending={"pass": "Pass 3b", "thread_id": str(UUID(int=7)),
                               "claims": ["C2", "C5"], "halved": True})
        assert point.pending_batch("Pass 3b") == (["C2", "C5"], True)
        assert point.pending_batch("Pass 3a") is None
        assert point.take_thread("Pass 3b") == UUID(int=7)
        assert point.pending_batch("Pass 3b") is None

    def test_a_thread_asked_about_the_whole_pass_names_no_claims(self):
        point = resume.ResumePoint(
            run=None, pending={"pass": "Pass 4", "thread_id": str(UUID(int=8))})
        assert point.pending_batch("Pass 4") == (None, False)
