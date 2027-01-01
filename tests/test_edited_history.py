"""
test_edited_history.py

A conversation whose system prompt changed, or whose older messages were
summarized, on a model that checks for it.

Anthropic's newest models sign each thinking block for the conversation it
was written in: the system prompt, the tools and every message before it.
They refuse a request that sends one back after any of those changed, with a
400 that a retry cannot clear. The harness changes both: a turn's system
prompt holds the goal, the checklist, the skills and the memories as they
stand, and a fold replaces the messages in front of the ones it keeps. So a
goal set in the middle of a chat ended the chat.

`Signing` stands in for the API and does the check itself, from the request
alone, over the real SDK and a MockTransport. The live service was not tried.
"""

import copy
import hashlib
import json
import logging

import httpx2
import pytest

import core.client as client
from core import compaction, config_loader, provider_errors
from core.client import call_model_stream
from core.loop import RunAgentLoop
from core.memory import ConversationMemory
from tests.test_empty_reply_refusal import EVENT_STREAM, _sse
from tests.test_sdk_conformance import real_package

ANTHROPIC, MODEL = "ANTHROPIC", "m"
BETA = "thinking-binding-controls-2026-08-01"

#: The refusal as Anthropic documents it.
BOUND = ("messages.{0}.content.0: Invalid `signature` in `thinking` block. "
         "The block is bound to a different conversation. Remove the block, "
         "or set `thinking.block_binding.prefix_mismatch_behavior` to "
         "\"drop_block\".")
#: A damaged signature: the same first sentence, and another problem.
DAMAGED = "messages.1.content.0: Invalid `signature` in `thinking` block."


def _without_thinking(messages):
    messages = copy.deepcopy(messages)
    for message in messages:
        if isinstance(message["content"], list):
            message["content"] = [b for b in message["content"]
                                  if b.get("type") != "thinking"]
    return messages


def _signature(body, before):
    """What a block written after *before* messages is signed for."""
    held = [body.get("system"), body.get("tools"),
            _without_thinking(body["messages"][:before])]
    return hashlib.sha256(json.dumps(held, sort_keys=True).encode()).hexdigest()


def _refusal(message, status=400):
    return httpx2.Response(status, json={"type": "error", "error": {
        "type": "invalid_request_error", "message": message}})


class Signing:
    """A model that makes the check. `calls` is how many of its first
    replies call a tool; `takes_beta` False is a gateway that does not know
    the field; `resend` replaces its answer to the second attempt."""

    def __init__(self, calls=0, checks=True, takes_beta=True, resend=None):
        self.calls = calls
        self.checks = checks
        self.takes_beta = takes_beta
        self.resend = resend
        self.seen = []
        self.betas = []
        self.kept = []
        self.refused = 0
        self.replies = 0

    def handler(self, request):
        if request.method == "GET":     # the model's window, or its efforts
            return _refusal("no such model", 404)
        body = json.loads(request.content)
        self.seen.append(body)
        self.betas.append(request.headers.get("anthropic-beta"))
        binding = (body.get("thinking") or {}).get("block_binding")
        if binding is not None:
            assert body["thinking"]["type"] == "adaptive"
            if not self.takes_beta or self.betas[-1] != BETA:
                return _refusal("block_binding: Extra inputs are not permitted")
            if self.resend is not None:
                return self.resend
        kept = 0
        for index, message in enumerate(body["messages"]):
            for block in message["content"]:
                if not isinstance(block, dict) or \
                        block.get("type") != "thinking":
                    continue
                if block["signature"] == _signature(body, index):
                    kept += 1
                elif self.checks and binding != {
                        "prefix_mismatch_behavior": "drop_block"}:
                    self.refused += 1
                    return _refusal(BOUND.format(index))
        self.kept.append(kept)
        return httpx2.Response(200, headers={"content-type": EVENT_STREAM},
                               content=self._reply(body))

    def _reply(self, body):
        self.replies += 1
        signature = _signature(body, len(body["messages"]))
        call = self.replies <= self.calls
        last = ({"type": "tool_use", "id": f"c{self.replies}",
                 "name": "probe", "input": {}} if call
                else {"type": "text", "text": ""})
        delta = ({"type": "input_json_delta", "partial_json": "{}"} if call
                 else {"type": "text_delta", "text": "Fine."})
        payloads = [
            {"type": "message_start", "message": {
                "id": "msg", "type": "message", "role": "assistant",
                "model": MODEL, "content": [], "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": 5, "output_tokens": 0}}},
            {"type": "content_block_start", "index": 0, "content_block": {
                "type": "thinking", "thinking": "", "signature": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {
                "type": "signature_delta", "signature": signature}},
            {"type": "content_block_stop", "index": 0},
            {"type": "content_block_start", "index": 1, "content_block": last},
            {"type": "content_block_delta", "index": 1, "delta": delta},
            {"type": "content_block_stop", "index": 1},
            {"type": "message_delta", "delta": {
                "stop_reason": "tool_use" if call else "end_turn",
                "stop_sequence": None}, "usage": {"output_tokens": 1}},
            {"type": "message_stop"}]
        return _sse(*payloads, done=False,
                    events=[p["type"] for p in payloads])


@pytest.fixture
def on(monkeypatch, fake_storage):
    """`on(server)`: the ANTHROPIC provider is answered by that server."""
    monkeypatch.setattr("core.client.load_provider_data", lambda: {})
    monkeypatch.setattr("tools.registry.registry.dispatch",
                        lambda *a, **kw: {"result": "ok"})
    with real_package("anthropic", "httpx"):
        import anthropic

        def use(server):
            sdk = anthropic.Anthropic(
                api_key="unused", base_url="http://localhost", max_retries=0,
                http_client=httpx2.Client(
                    transport=httpx2.MockTransport(server.handler)))
            monkeypatch.setattr("core.loop.api_initialization",
                                lambda provider: sdk)
            server.sdk = sdk
            return server
        yield use


def _chat(thread=None, system="Be brief.", effort=None):
    return RunAgentLoop.run_agent_conversation(
        user_goal="Go.", model=MODEL, provider_name=ANTHROPIC,
        thread_id=thread, system_prompt=system, effort=effort)


class TestAConversationThatChanged:

    def test_one_that_did_not_change_is_never_refused(self, on):
        """Control, and the harness's own half of the bargain: a turn is
        sent back exactly as it was the first time."""
        server = on(Signing(calls=2))
        thread = _chat().thread_id
        _chat(thread)
        assert server.refused == 0
        assert server.kept[-1] == 3
        assert not any(server.betas)
        assert all("thinking" not in body for body in server.seen)

    def test_a_changed_system_prompt_goes_on(self, on, caplog):
        server = on(Signing(calls=1))
        thread = _chat().thread_id
        with caplog.at_level(logging.WARNING, logger="core.client"):
            answer = _chat(thread, system="Be brief.\n\nGoal: ship it.")

        assert answer.text == "Fine."
        assert server.refused == 1
        assert server.seen[-1]["messages"] == server.seen[-2]["messages"]
        assert "this conversation changed" in caplog.text

    def test_the_turn_being_worked_on_keeps_its_reasoning(self, on):
        """Why the API is asked to leave blocks out, and not the harness
        that takes them all out."""
        server = on(Signing(calls=1))
        thread = _chat().thread_id
        server.calls = server.replies + 2
        _chat(thread, system="Changed.")
        assert server.kept[-1] == 2

    def test_a_fold_goes_on(self, on, mocker, real_harness_tier):
        config_loader.initialize(str(real_harness_tier))
        server = on(Signing(calls=1))
        thread = _chat().thread_id
        for _ in range(3):
            _chat(thread)
        assert server.refused == 0
        mocker.patch.object(compaction, "_summarize",
                            return_value="What was said.")
        notice = compaction.compact(
            ConversationMemory(thread_id=thread), MODEL, ANTHROPIC,
            overrides={"keep_recent_turns": 1, "keep_recent_tokens": 1,
                       "trigger_tokens": 1000, "warning_margin_tokens": 100})
        assert notice["status"] == "folded"

        assert _chat(thread).text == "Fine."
        assert server.refused == 1

    @pytest.mark.parametrize("effort, sent", [
        (None, {"type": "adaptive"}),
        ("high", {"type": "adaptive", "display": "summarized"})])
    def test_only_the_one_field_is_added(self, on, monkeypatch, effort, sent):
        monkeypatch.setattr(client, "effort_levels_for_model",
                            lambda *a, **kw: ["high"])
        server = on(Signing())
        thread = _chat(effort=effort).thread_id
        _chat(thread, system="Changed.", effort=effort)
        first, second = server.seen[-2:]
        assert second.pop("thinking") == {
            **sent, "block_binding": {"prefix_mismatch_behavior": "drop_block"}}
        first.pop("thinking", None)
        assert first == second

    def test_the_next_call_is_not_refused_first(self, on):
        server = on(Signing())
        thread = _chat().thread_id
        _chat(thread, system="Changed.")
        _chat(thread, system="Changed again.")
        assert server.refused == 1
        assert server.betas == [None, None, BETA, BETA]

    def test_a_model_that_makes_no_check_is_never_sent_the_field(self, on):
        server = on(Signing(checks=False))
        thread = _chat().thread_id
        _chat(thread, system="Changed.")
        assert not any(server.betas)
        assert len(server.seen) == 2


class TestWhenTheResendDoesNotHelp:

    HISTORY = [
        {"role": "user", "content": "Go."},
        {"role": "assistant", "text": "Fine.", "tool_calls": [],
         "thinking": {"provider": ANTHROPIC, "model": MODEL, "blocks": [
             {"type": "thinking", "thinking": "", "signature": "old"}]}},
        {"role": "user", "content": "Go on."}]

    def _call(self, server):
        return list(call_model_stream(server.sdk, ANTHROPIC, MODEL,
                                      self.HISTORY, "sys", []))

    def test_a_gateway_without_the_field_raises_the_first_refusal(self, on):
        import anthropic

        server = on(Signing(takes_beta=False))
        with pytest.raises(anthropic.BadRequestError) as caught:
            self._call(server)
        assert "bound to a different conversation" in str(caught.value)
        assert len(server.seen) == 2
        assert not client._leaves_out_unmatched

    def test_one_that_failed_in_transit_raises_its_own(self, on):
        import anthropic

        server = on(Signing(resend=_refusal("overloaded", 503)))
        with pytest.raises(anthropic.InternalServerError) as caught:
            self._call(server)
        assert provider_errors.is_transient(caught.value)
        assert isinstance(caught.value.__cause__, anthropic.BadRequestError)
        assert not client._leaves_out_unmatched

    def test_a_ceiling_refused_on_the_resend_is_still_lowered(self, on):
        """The two resends meet: the inner one reads its own refusal."""
        server = on(Signing())
        plain = server.handler

        def capped(request):
            body = json.loads(request.content)
            if "thinking" in body and body["max_tokens"] > 8192:
                return _refusal("max_tokens: 32000 > 8192, which is the "
                                "maximum allowed number of output tokens")
            return plain(request)

        server.handler = capped
        on(server)
        response = self._call(server)[-1].final_response
        assert (response.text, response.ceiling) == ("Fine.", 8192)

    def test_a_damaged_signature_is_not_this(self):
        class Refused(Exception):
            status_code = 400

        assert not provider_errors.refuses_edited_history(Refused(DAMAGED))
        assert provider_errors.refuses_edited_history(
            Refused(BOUND.format(1)))


def test_a_run_records_that_reasoning_was_left_out(on, monkeypatch):
    recorded = []
    monkeypatch.setattr(client, "_research_adjustment",
                        lambda *row: recorded.append(row))
    on(Signing())
    thread = _chat().thread_id
    _chat(thread, system="Changed.")
    _chat(thread, system="Changed again.")
    assert recorded == [
        (ANTHROPIC, MODEL, "thinking_blocks", "all", "matching",
         "provider_accepted_unmatched_left_out"),
        (ANTHROPIC, MODEL, "thinking_blocks", "all", "matching",
         "remembered_unmatched_left_out")]
