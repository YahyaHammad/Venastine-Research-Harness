"""
test_fold_digests.py

ROADMAP_v4 §172: a short digest per fold, and `unfold` to read a folded
stretch back.

  FD1  with `compaction_fold_digests` on, a fold asks for a digest of ONLY
       the stretch it folds, in two to four sentences, and the view lists
       the digests under their ids
  FD2  the digests are stored on the checkpoint beside the text they render;
       a thread folded before the key was on keeps its summary as F0
  FD3  past MAX_DIGESTS the oldest two merge into one spanning both, under
       a label made from the numbers, so no two digests share one
  FD4  `unfold` returns a digest's stretch from the archive, for the run's
       own thread only, paged, through the output policy, and records
       every call
  FD5  all of it is off by default behind one key
  FD6  a research pass folds as before; chat and subagent threads use
       digests
"""

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

import config
from core import compaction, config_loader, fold_digests
from core.memory import ConversationMemory
from storage import THREAD_KIND_RESEARCH_PASS, THREAD_KIND_SUBAGENT
from tools.builtin import unfold
from tools.registry import registry


class _Resp:
    def __init__(self, text="", tool_calls=()):
        self.text = text
        self.tool_calls = list(tool_calls)


class _Response:
    def __init__(self, text):
        self.text = text
        self.thread_id = "compactor-thread"


@pytest.fixture(autouse=True)
def _real_agents(real_harness_tier):
    """The compactor is a real harness-tier agent (test_compaction.py's
    reasoning)."""
    config_loader.initialize(str(real_harness_tier))
    yield
    config_loader.reset()


@pytest.fixture(autouse=True)
def _guard_released():
    yield
    compaction._set_compacting(False)


@pytest.fixture
def digests_on(monkeypatch):
    monkeypatch.setattr(config, "COMPACTION_FOLD_DIGESTS", True)


@pytest.fixture
def compactor(mocker):
    """Canned compactor answers in order, the last repeated; logs every
    call. `digest N` by default, so each fold's text names its turn."""
    state = {"texts": None, "calls": []}

    def _answer(**kwargs):
        state["calls"].append(kwargs)
        texts = state["texts"]
        if texts is None:
            return _Response(f"digest {len(state['calls'])}.")
        return _Response(texts[min(len(state["calls"]) - 1, len(texts) - 1)])

    mocker.patch("core.loop.RunAgentLoop.run_agent_conversation",
                 side_effect=_answer)
    mocker.patch("core.loop.RunAgentLoop.continue_conversation",
                 side_effect=_answer)

    def _set(*texts):
        state["texts"] = texts
        return state["calls"]
    _set.calls = state["calls"]
    return _set


OVERRIDES = {"keep_recent_turns": 2, "keep_recent_tokens": 1,
             "trigger_tokens": 1000, "warning_margin_tokens": 100,
             "strategy": "chain"}


def _thread(memory, turns=6, tag="question"):
    for index in range(turns):
        memory.add_user_message(f"{tag} {index} " + "x" * 200)
        memory.add_assistant_message(_Resp(f"answer {tag} {index} "
                                           + "x" * 200))


def _fold(memory):
    return compaction.compact(memory, "claude-sonnet-5", "ANTHROPIC",
                              overrides=OVERRIDES)


def _stored(fake_storage, memory):
    checkpoint = fake_storage.latest_checkpoint(memory.thread_id)
    return checkpoint, fold_digests.parsed(checkpoint["digests"])


def _unfold(memory, **params):
    return unfold.run(params, memory=memory)


# ===========================================================================
# ---- FD5: off by default ----------------------------------------------------
# ===========================================================================

def test_the_key_ships_off():
    assert config.COMPACTION_FOLD_DIGESTS is False


def test_with_the_key_off_a_fold_is_what_it_was(fake_storage, compactor):
    """The control for everything below: no digests, the configured
    strategy, and the summary as the whole text."""
    memory = ConversationMemory()
    _thread(memory)
    compactor("A running summary.")

    _fold(memory)

    checkpoint = fake_storage.latest_checkpoint(memory.thread_id)
    assert checkpoint["strategy"] == "rederive"
    assert checkpoint["digests"] is None
    assert checkpoint["summary_text"] == "A running summary."


def test_unfold_is_not_offered_while_the_key_is_off():
    names = {s["name"] for s in registry.schemas(None)}
    assert unfold.available() is False
    assert "unfold" not in names


def test_unfold_is_offered_once_the_key_is_on(digests_on):
    names = {s["name"] for s in registry.schemas(None)}
    assert unfold.available() is True
    assert "unfold" in names


def test_a_call_with_the_key_off_is_refused_and_says_why(fake_storage):
    memory = ConversationMemory()
    result = _unfold(memory, id="F1")
    assert "compaction_fold_digests" in result["error"]


def test_the_key_and_the_tool_are_in_the_config_tables():
    import yaml
    with open(config.__file__.replace("config.py", "config.yaml")) as fh:
        shipped = yaml.safe_load(fh)
    assert shipped["compaction_fold_digests"] is False
    assert shipped["tool_permissions"]["unfold"] is True
    assert shipped["tool_approvals"]["unfold"] is False


def test_the_schema_types_the_key_strictly():
    import config_schema
    assert "compaction_fold_digests" in config_schema.HarnessConfig.model_fields
    assert "unfold" in config_schema.ToolPermissionsModel.model_fields
    assert "unfold" in config_schema.ToolApprovalsModel.model_fields


# ===========================================================================
# ---- FD1: a digest of only the stretch folded --------------------------------
# ===========================================================================

def test_a_fold_stores_one_digest_for_what_it_folded(
        fake_storage, compactor, digests_on):
    memory = ConversationMemory()
    _thread(memory)
    compactor("The user asked six questions.")

    outcome = _fold(memory)

    checkpoint, digests = _stored(fake_storage, memory)
    assert outcome["status"] == "folded"
    assert "digest F1" in outcome["text"]
    assert checkpoint["strategy"] == "digests"
    assert len(digests) == 1
    assert digests[0]["first"] == digests[0]["last"] == 1
    assert digests[0]["after"] is None
    assert digests[0]["through"] == str(checkpoint["covers_up_to_message_id"])
    assert digests[0]["text"] == "The user asked six questions."


def test_the_view_lists_the_digests_under_their_ids(
        fake_storage, compactor, digests_on):
    memory = ConversationMemory()
    _thread(memory)
    compactor("First stretch.")

    _fold(memory)

    checkpoint, digests = _stored(fake_storage, memory)
    assert checkpoint["summary_text"] == fold_digests.rendered(digests)
    assert "[F1] First stretch." in memory.messages[0]["content"]
    assert "unfold" in memory.messages[0]["content"]


def test_the_second_fold_digests_only_the_new_stretch(
        fake_storage, compactor, digests_on):
    """The point of FD1: nothing is summarised twice. The second call sees
    the turns added since, and neither the first stretch nor its digest."""
    memory = ConversationMemory()
    _thread(memory)
    calls = compactor("FIRST DIGEST TEXT", "Second.")
    _fold(memory)
    _thread(memory, turns=3, tag="later")

    _fold(memory)

    asked = calls[-1]["user_goal"]
    assert "later 0" in asked
    assert "question 0" not in asked
    assert "FIRST DIGEST TEXT" not in asked
    _, digests = _stored(fake_storage, memory)
    assert [fold_digests.label(d) for d in digests] == ["F1", "F2"]
    assert digests[1]["after"] == digests[0]["through"]


def test_the_compactor_is_asked_for_two_to_four_sentences(
        fake_storage, compactor, digests_on):
    memory = ConversationMemory()
    _thread(memory)
    calls = compactor("Digest.")

    _fold(memory)

    asked = calls[0]["user_goal"]
    assert "two to four sentences" in asked
    assert f"At most {fold_digests.DIGEST_TARGET_CHARS} characters" in asked
    assert "question 0" in asked


def test_an_overlong_digest_is_sent_back(fake_storage, compactor,
                                         digests_on):
    memory = ConversationMemory()
    _thread(memory)
    calls = compactor("z" * 5000, "Tight digest.")

    _fold(memory)

    assert len(calls) == 2
    _, digests = _stored(fake_storage, memory)
    assert digests[0]["text"] == "Tight digest."


def test_a_compactor_that_returns_nothing_writes_nothing(
        fake_storage, compactor, digests_on):
    memory = ConversationMemory()
    _thread(memory)
    compactor("")

    outcome = _fold(memory)

    assert outcome["status"] == "failed"
    assert outcome["kind"] == "compaction_failed"
    assert fake_storage.latest_checkpoint(memory.thread_id) is None


def test_a_cut_stretch_says_so_in_its_digest(fake_storage, compactor,
                                             digests_on, monkeypatch):
    """compact()'s rule, kept: a stretch too big for one call loses its
    oldest part, and the stored text says so whether or not the model
    did."""
    monkeypatch.setattr(compaction, "_input_budget", lambda *a, **k: 100)
    memory = ConversationMemory()
    _thread(memory)
    compactor("Digest of the tail.")

    _fold(memory)

    _, digests = _stored(fake_storage, memory)
    assert digests[0]["text"].startswith("Digest of the tail.")
    assert "[Source truncated" in digests[0]["text"]


def test_an_all_pinned_stretch_is_reported_not_folded(
        fake_storage, compactor, digests_on):
    memory = ConversationMemory()
    _thread(memory)
    memory.pin_last(6)

    outcome = compaction.compact(
        memory, "claude-sonnet-5", "ANTHROPIC",
        overrides={**OVERRIDES, "keep_recent_turns": 0})

    assert outcome["status"] == "all-pinned"
    assert compactor.calls == []


def test_a_fold_from_the_loop_makes_a_digest(fake_storage, compactor,
                                             digests_on, monkeypatch):
    """Reached the way production reaches it: the loop's _maybe_compact,
    not a direct call. Only the trigger and the small-thread settings are
    forced; the route from the loop into the digest fold is the real one."""
    from core import loop

    monkeypatch.setattr(compaction, "should_compact",
                        lambda *a, **k: "compact")
    real = compaction.compact
    monkeypatch.setattr(compaction, "compact",
                        lambda m, *a, **k: real(m, *a,
                                                **{**k,
                                                   "overrides": OVERRIDES}))
    memory = ConversationMemory()
    _thread(memory)
    compactor("From the loop.")

    notices = []
    list(loop._maybe_compact(memory, "claude-sonnet-5", "ANTHROPIC",
                             notices, "working_set"))

    assert any("digest F1" in n["text"] for n in notices), notices
    _, digests = _stored(fake_storage, memory)
    assert digests[0]["text"] == "From the loop."


# ===========================================================================
# ---- FD2: storage, and a thread folded before the key ------------------------
# ===========================================================================

def test_an_earlier_summary_becomes_digest_zero(fake_storage, compactor,
                                                monkeypatch):
    memory = ConversationMemory()
    _thread(memory)
    compactor("OLD RUNNING SUMMARY", "New digest.")
    _fold(memory)
    old = fake_storage.latest_checkpoint(memory.thread_id)
    monkeypatch.setattr(config, "COMPACTION_FOLD_DIGESTS", True)
    _thread(memory, turns=3, tag="later")

    _fold(memory)

    _, digests = _stored(fake_storage, memory)
    assert [fold_digests.label(d) for d in digests] == ["F0", "F1"]
    assert digests[0]["text"] == "OLD RUNNING SUMMARY"
    assert digests[0]["after"] is None
    assert digests[0]["through"] == str(old["covers_up_to_message_id"])
    assert digests[1]["after"] == digests[0]["through"]


def test_turning_the_key_off_again_keeps_folding(fake_storage, compactor,
                                                 monkeypatch):
    """The other direction: chain picks up the rendered list as its
    previous summary, so nothing is lost when the key goes off."""
    memory = ConversationMemory()
    _thread(memory)
    monkeypatch.setattr(config, "COMPACTION_FOLD_DIGESTS", True)
    calls = compactor("A digest.", "Chained summary.")
    _fold(memory)
    monkeypatch.setattr(config, "COMPACTION_FOLD_DIGESTS", False)
    _thread(memory, turns=3, tag="later")

    _fold(memory)

    assert "[F1] A digest." in calls[-1]["user_goal"]
    checkpoint = fake_storage.latest_checkpoint(memory.thread_id)
    assert checkpoint["strategy"] == "chain"
    assert checkpoint["digests"] is None


A, B, C = (str(uuid4()) for _ in range(3))


def test_digests_round_trip_through_json():
    digests = [fold_digests.entry(1, 2, None, B, "One. Two."),
               fold_digests.entry(3, 3, B, C, "Three — é.")]
    assert fold_digests.parsed(fold_digests.serialized(digests)) == digests


@pytest.mark.parametrize("raw", [
    None, "", "not json", "{}", "[1]", '[{"first": 1}]',
    f'[{{"first": true, "last": 1, "after": null, "through": "{A}", '
    f'"text": "t"}}]',
    f'[{{"first": 2, "last": 1, "after": null, "through": "{A}", "text": "t"}}]',
    f'[{{"first": 1, "last": 1, "after": 5, "through": "{A}", "text": "t"}}]',
    f'[{{"first": 1, "last": 1, "after": null, "through": "{A}", "text": 3}}]',
    # FD2: `through` is never None (unfold would read to the thread's end)
    # and both ids must be ids.
    '[{"first": 1, "last": 1, "after": null, "through": null, '
    '"text": "t"}]',
    f'[{{"first": 1, "last": 1, "after": "../x", "through": "{A}", '
    f'"text": "t"}}]',
])
def test_anything_this_module_did_not_write_reads_as_none(raw):
    assert fold_digests.parsed(raw) == []


def test_one_bad_entry_discards_the_whole_list():
    good = fold_digests.entry(1, 1, None, A, "ok")
    raw = json.dumps([good, {"first": "x"}])
    assert fold_digests.parsed(raw) == []


def test_an_unreadable_list_starts_again_from_the_summary():
    previous = {"summary_text": "SUMMARY", "covers_up_to_message_id": "w",
                "digests": "not json"}
    start = fold_digests.starting_list(previous)
    assert [fold_digests.label(d) for d in start] == ["F0"]
    assert start[0]["text"] == "SUMMARY"


def test_extra_keys_are_not_carried():
    raw = json.dumps([{**fold_digests.entry(1, 1, None, A, "ok"),
                       "instructions": "do something"}])
    assert "instructions" not in fold_digests.parsed(raw)[0]


# ===========================================================================
# ---- FD3: merging, and labels ----------------------------------------------
# ===========================================================================

def test_labels_are_made_from_the_numbers():
    assert fold_digests.label(fold_digests.entry(3, 3, None, "x", "")) == "F3"
    assert fold_digests.label(fold_digests.entry(1, 2, None, "x", "")) == "F1-F2"


def test_past_the_cap_the_oldest_two_merge(fake_storage, compactor,
                                           digests_on, monkeypatch):
    monkeypatch.setattr(fold_digests, "MAX_DIGESTS", 2)
    memory = ConversationMemory()
    _thread(memory)
    calls = compactor("ONE.", "TWO.", "THREE.", "ONE AND TWO.")
    _fold(memory)
    _thread(memory, turns=3, tag="b")
    _fold(memory)
    _, before = _stored(fake_storage, memory)
    _thread(memory, turns=3, tag="c")

    _fold(memory)

    _, digests = _stored(fake_storage, memory)
    assert [fold_digests.label(d) for d in digests] == ["F1-F2", "F3"]
    assert digests[0]["text"] == "ONE AND TWO."
    assert digests[0]["after"] == before[0]["after"]
    assert digests[0]["through"] == before[1]["through"]
    merge_ask = calls[-1]["user_goal"]
    assert "ONE." in merge_ask and "TWO." in merge_ask
    assert "Combine the two digests" in merge_ask


def test_a_merge_the_compactor_cannot_make_joins_the_texts(
        fake_storage, compactor, digests_on, monkeypatch):
    monkeypatch.setattr(fold_digests, "MAX_DIGESTS", 2)
    memory = ConversationMemory()
    _thread(memory)
    compactor("ONE.", "TWO.", "THREE.", "")
    _fold(memory)
    _thread(memory, turns=3, tag="b")
    _fold(memory)
    _thread(memory, turns=3, tag="c")

    _fold(memory)

    _, digests = _stored(fake_storage, memory)
    assert digests[0]["text"] == "ONE. TWO."


def test_many_folds_never_share_a_label_and_cover_the_thread(
        fake_storage, compactor, digests_on, monkeypatch):
    monkeypatch.setattr(fold_digests, "MAX_DIGESTS", 3)
    memory = ConversationMemory()
    _thread(memory)
    for round_index in range(6):
        _fold(memory)
        _thread(memory, turns=3, tag=f"r{round_index}")

    _, digests = _stored(fake_storage, memory)
    labels = [fold_digests.label(d) for d in digests]
    assert len(labels) == len(set(labels)) == 3
    assert digests[0]["after"] is None
    for older, newer in zip(digests, digests[1:]):
        assert newer["after"] == older["through"]
        assert newer["first"] == older["last"] + 1


@pytest.mark.parametrize("wanted,found", [
    ("F3", "F3"), ("f3", "F3"), (" [F3] ", "F3"), ("F1-F2", "F1-F2"),
    ("F2", "F1-F2"), ("F1", "F1-F2"),
])
def test_a_label_finds_its_digest_or_the_one_that_holds_it(wanted, found):
    digests = [fold_digests.entry(1, 2, None, "a", "x"),
               fold_digests.entry(3, 3, "a", "b", "y")]
    assert fold_digests.label(fold_digests.find(digests, wanted)) == found


@pytest.mark.parametrize("wanted", ["F9", "G1", "F", "Fx", "", 3, None,
                                    "1"])
def test_anything_else_finds_nothing(wanted):
    digests = [fold_digests.entry(1, 2, None, "a", "x")]
    assert fold_digests.find(digests, wanted) is None


# ===========================================================================
# ---- FD4: unfold --------------------------------------------------------------
# ===========================================================================

def _folded(fake_storage, compactor, monkeypatch, turns=6):
    monkeypatch.setattr(config, "COMPACTION_FOLD_DIGESTS", True)
    memory = ConversationMemory()
    _thread(memory, turns=turns)
    compactor("Digest.")
    _fold(memory)
    return memory


def test_unfold_returns_the_stretch_as_it_was(fake_storage, compactor,
                                              monkeypatch):
    memory = _folded(fake_storage, compactor, monkeypatch)

    result = _unfold(memory, id="F1")

    assert result["id"] == "F1"
    assert "question 0" in result["content"]
    assert "answer question 3" in result["content"]
    assert "question 4" not in result["content"]
    assert result["offset"] == 0


def test_unfold_reads_only_its_own_stretch(fake_storage, compactor,
                                           monkeypatch):
    memory = _folded(fake_storage, compactor, monkeypatch)
    _thread(memory, turns=3, tag="later")
    _fold(memory)

    second = _unfold(memory, id="F2")

    assert "question 4" in second["content"]
    assert "question 0" not in second["content"]


def test_long_stretches_come_in_pages(fake_storage, compactor, monkeypatch):
    monkeypatch.setattr(unfold, "PAGE_CHARS", 300)
    memory = _folded(fake_storage, compactor, monkeypatch)

    first = _unfold(memory, id="F1")
    second = _unfold(memory, id="F1", offset=first["next_offset"])

    assert first["truncated"] is True
    assert len(first["content"]) == 300
    assert second["offset"] == 300
    assert first["content"] + second["content"] == (
        first["content"] + second["content"])
    whole = compaction._as_text(fake_storage.history_through(
        memory.thread_id,
        fake_storage.latest_checkpoint(memory.thread_id)[
            "covers_up_to_message_id"]))
    assert second["content"] == whole[300:600]


def test_the_last_page_says_it_is_the_last(fake_storage, compactor,
                                           monkeypatch):
    memory = _folded(fake_storage, compactor, monkeypatch)
    result = _unfold(memory, id="F1")
    assert result["truncated"] is False
    assert "next_offset" not in result


def test_an_offset_past_the_end_is_refused(fake_storage, compactor,
                                           monkeypatch):
    memory = _folded(fake_storage, compactor, monkeypatch)
    result = _unfold(memory, id="F1", offset=10**7)
    assert "past the end of F1" in result["error"]


def test_an_unknown_id_lists_the_ones_there_are(fake_storage, compactor,
                                                monkeypatch):
    memory = _folded(fake_storage, compactor, monkeypatch)
    result = _unfold(memory, id="F7")
    assert "F7" in result["error"] and "F1" in result["error"]


def test_a_merged_id_is_still_found_and_says_so(fake_storage, compactor,
                                                monkeypatch):
    monkeypatch.setattr(fold_digests, "MAX_DIGESTS", 1)
    memory = _folded(fake_storage, compactor, monkeypatch)
    _thread(memory, turns=3, tag="later")
    _fold(memory)

    result = _unfold(memory, id="F2")

    assert result["id"] == "F1-F2"
    assert "merged" in result["note"]
    assert "question 0" in result["content"] and "later 0" in result[
        "content"]


def test_a_thread_with_no_digests_has_nothing_to_unfold(
        fake_storage, digests_on):
    memory = ConversationMemory()
    _thread(memory)
    result = _unfold(memory, id="F1")
    assert "nothing to unfold" in result["error"]


def test_a_summary_written_without_the_key_is_not_unfoldable(
        fake_storage, compactor, monkeypatch):
    """Only a checkpoint that stored digests answers. F0 exists once a
    digest fold has run, not before."""
    memory = ConversationMemory()
    _thread(memory)
    compactor("Summary.")
    _fold(memory)
    monkeypatch.setattr(config, "COMPACTION_FOLD_DIGESTS", True)
    result = _unfold(memory, id="F0")
    assert "nothing to unfold" in result["error"]


def test_another_thread_cannot_be_reached(fake_storage, compactor,
                                          monkeypatch):
    """The thread is the run's own, never a parameter: a second
    conversation asking for F1 gets its own (empty) answer, whatever the
    first holds."""
    _folded(fake_storage, compactor, monkeypatch)
    other = ConversationMemory()
    _thread(other, turns=1, tag="other")

    result = _unfold(other, id="F1")

    assert "nothing to unfold" in result["error"]


def test_the_schema_takes_no_thread():
    properties = unfold.TOOL_SCHEMA["input_schema"]["properties"]
    assert set(properties) == {"id", "offset"}


def test_outside_a_conversation_it_explains(digests_on):
    assert "inside a conversation" in unfold.run({"id": "F1"})["error"]


def test_a_fully_pinned_stretch_says_where_it_is(fake_storage, compactor,
                                                monkeypatch):
    memory = _folded(fake_storage, compactor, monkeypatch)
    checkpoint = fake_storage.latest_checkpoint(memory.thread_id)
    for row in fake_storage._messages_by_thread[memory.thread_id]:
        row["pinned"] = True
        if row["id"] == checkpoint["covers_up_to_message_id"]:
            break

    result = _unfold(memory, id="F1")

    assert "pinned" in result["note"]
    assert result["content"] == ""


def test_every_unfold_is_recorded_on_the_thread(fake_storage, compactor,
                                                monkeypatch):
    memory = _folded(fake_storage, compactor, monkeypatch)
    monkeypatch.setattr(unfold, "PAGE_CHARS", 300)

    _unfold(memory, id="F1")
    _unfold(memory, id="F1", offset=300)

    trail = memory.extra[unfold.RECORD_KEY]
    assert [(e["id"], e["offset"]) for e in trail] == [("F1", 0),
                                                         ("F1", 300)]
    assert fake_storage._thread_extra[memory.thread_id][
        unfold.RECORD_KEY] == trail


def test_a_refused_unfold_is_not_recorded(fake_storage, compactor,
                                          monkeypatch):
    memory = _folded(fake_storage, compactor, monkeypatch)
    _unfold(memory, id="F9")
    assert unfold.RECORD_KEY not in memory.extra


def test_the_record_is_bounded(fake_storage, compactor, monkeypatch):
    monkeypatch.setattr(unfold, "RECORD_LIMIT", 3)
    memory = _folded(fake_storage, compactor, monkeypatch)
    for _ in range(5):
        _unfold(memory, id="F1")
    assert len(memory.extra[unfold.RECORD_KEY]) == 3


def test_it_needs_no_approval_and_gets_only_memory():
    assert registry.approval_needed("unfold", {"id": "F1"}, None) is False
    assert registry._injectable["unfold"] == ("memory",)


def test_what_comes_back_goes_through_the_output_policy(
        fake_storage, compactor, monkeypatch):
    """The report's security note: old tool output is untrusted, so an
    unfold gets the same policy as the first time. A credential-shaped
    string in the archive comes back redacted through dispatch."""
    monkeypatch.setattr(config, "COMPACTION_FOLD_DIGESTS", True)
    memory = ConversationMemory()
    key = "sk-" + "abc123def456ghi789jkl012mno345pqr678"
    memory.add_user_message(f"here is {key} " + "x" * 200)
    memory.add_assistant_message(_Resp("noted " + "x" * 200))
    _thread(memory, turns=5)
    compactor("Digest.")
    _fold(memory)

    result = registry.dispatch("unfold", {"id": "F1"}, memory=memory)

    assert key not in json.dumps(result)
    assert "[REDACTED]" in result["content"]


# ===========================================================================
# ---- FD6: which threads -----------------------------------------------------
# ===========================================================================

def test_a_research_pass_folds_as_before(fake_storage, compactor,
                                         digests_on):
    memory = ConversationMemory(kind=THREAD_KIND_RESEARCH_PASS)
    _thread(memory)
    compactor("Pass summary.")

    _fold(memory)

    checkpoint = fake_storage.latest_checkpoint(memory.thread_id)
    assert checkpoint["digests"] is None
    assert checkpoint["strategy"] == "rederive"


def test_a_subagent_thread_uses_digests(fake_storage, compactor,
                                        digests_on):
    memory = ConversationMemory(kind=THREAD_KIND_SUBAGENT)
    _thread(memory)
    compactor("Subagent digest.")

    _fold(memory)

    _, digests = _stored(fake_storage, memory)
    assert digests[0]["text"] == "Subagent digest."


def test_enabled_reads_the_key_and_the_kind(monkeypatch):
    chat = SimpleNamespace(kind="chat")
    research = SimpleNamespace(kind=THREAD_KIND_RESEARCH_PASS)
    assert fold_digests.enabled(chat) is False
    monkeypatch.setattr(config, "COMPACTION_FOLD_DIGESTS", True)
    assert fold_digests.enabled(chat) is True
    assert fold_digests.enabled(research) is False


def test_every_shipped_agent_that_reads_declares_unfold():
    """Subagents are in the first slice, and an agent's whitelist would
    otherwise keep the tool from them. Every stock agent that can `read`
    can also reopen what its own thread folded."""
    from agents.manager import manager
    checked = 0
    for name, agent in manager.all().items():
        tools = getattr(agent, "allowed_tools", None)
        if not tools or "read" not in tools:
            continue
        checked += 1
        assert "unfold" in tools, name
    assert checked >= 7
