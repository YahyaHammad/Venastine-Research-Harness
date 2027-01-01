"""
test_client_streaming.py

Direct unit tests for core/client.py's call_model_stream() — the three
provider streaming implementations and the D21 usage-or-raise rule. These
run the REAL function bodies (unlike the loop tests, which mock
call_model_stream wholesale), using hand-rolled fake clients passed in as
the `client` argument. No root-conftest SDK stub changes are needed because
call_model_stream takes `client` as a parameter.

`supports_stream_usage` is read via core.client.load_provider_data, which we
monkeypatch per test to control the D21 flag.

Most tests drain the stream via the local _drain() helper. That used to
be core.client.collect_response, deleted in #38 as a public entry point
with no production caller; the no-final contract it enforced now lives in
core/loop.py, and is tested there (test_streaming_loop.py).
"""

from types import SimpleNamespace

import pytest

from core.client import call_model_stream


def _drain(gen):
    """Return the final ModelResponse from a call_model_stream generator."""
    final = None
    for token in gen:
        if token.final_response is not None:
            final = token.final_response
    assert final is not None, "call_model_stream yielded no final response"
    return final


# ---------------------------------------------------------------------------
# ---- Anthropic ------------------------------------------------------------
# ---------------------------------------------------------------------------

def _text_event(text):
    """The SDK's synthetic TextEvent, in the shape call_model_stream reads.

    §38: the Anthropic branch iterates the STREAM, not stream.text_stream,
    because the two share one underlying iterator and only the former
    carries thinking. So the double is an iterable of typed events now
    rather than a list of strings -- see tests/BREAKING_CHANGES.md. The
    real field names are pinned against the installed SDK in
    tests/test_sdk_conformance.py; this file only has to agree with them.
    """
    return SimpleNamespace(type="text", text=text)


def _thinking_event(thinking):
    return SimpleNamespace(type="thinking", thinking=thinking)


class _FakeAnthropicStream:
    def __init__(self, events, final_message):
        self._events = list(events)
        self._final = final_message

    def __iter__(self):
        return iter(self._events)

    def get_final_message(self):
        return self._final

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeAnthropicClient:
    def __init__(self, events, final_message):
        # The kwargs are RECORDED, not swallowed by a **kwargs the test
        # cannot see. Batch 42's lesson, in the other file: a translation
        # asserted through its own function cannot detect a break in the
        # wiring that calls it, and replacing the arguments with None left
        # every modal test green.
        self.sent = []

        def _stream(**kwargs):
            self.sent.append(kwargs)
            return _FakeAnthropicStream(events, final_message)

        self.messages = SimpleNamespace(stream=_stream)


def test_stream_anthropic_text_and_tool_use(monkeypatch):
    monkeypatch.setattr("core.client.load_provider_data", lambda: {})

    final_message = SimpleNamespace(
        content=[
            SimpleNamespace(type="text", text="Searching now."),
            SimpleNamespace(type="tool_use", id="t1", name="web_search", input={"query": "x"}),
        ],
        usage=SimpleNamespace(input_tokens=11, output_tokens=7),
    )
    client = _FakeAnthropicClient(
        [_text_event("Searching "), _text_event("now.")], final_message)

    tokens = list(call_model_stream(
        client, "ANTHROPIC", "m", [], "sys", [],
    ))

    # text deltas yielded, then a terminal final_response
    deltas = [t.text_delta for t in tokens if t.text_delta is not None]
    assert deltas == ["Searching ", "now."]

    resp = tokens[-1].final_response
    assert resp.text == "Searching now."
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].name == "web_search"
    assert resp.tool_calls[0].input == {"query": "x"}
    assert resp.usage == {"input_tokens": 11, "output_tokens": 7}


def test_stream_anthropic_d21_raises_on_zero_usage_when_flag_true(monkeypatch):
    """#40. This branch was exempt from D21 until audit #40: it never read
    `supports_stream_usage`, on the reasoning that get_final_message()
    always carries usage.

    That is very likely true for anthropic==0.116.0, and is exactly the kind
    of assumption D21 exists because nobody can verify it from inside. The
    branch also used `getattr(usage_obj, "input_tokens", 0)` -- the softened
    form AGENTS.md forbids by name -- so on the DEFAULT provider an SDK field
    rename would have zeroed the budget silently, disabling both the budget
    stop condition and §21's compaction trigger. That is the mcp v1->v2
    failure mode, and #35 is this file's live example of it.
    """
    monkeypatch.setattr(
        "core.client.load_provider_data",
        lambda: {"ANTHROPIC": {"supports_stream_usage": True}},
    )
    # A final message whose usage fields are absent -- the shape a field
    # rename produces, and the one the getattr defaults used to swallow.
    final_message = SimpleNamespace(
        content=[SimpleNamespace(type="text", text="hi")],
        usage=SimpleNamespace(),
    )
    client = _FakeAnthropicClient([_text_event("hi")], final_message)

    with pytest.raises(RuntimeError, match="without usage"):
        _drain(call_model_stream(client, "ANTHROPIC", "m", [], "sys", []))


def test_stream_anthropic_honours_the_flag_rather_than_always_raising(monkeypatch):
    """The other half, and the reason the fix honours the flag instead of
    raising unconditionally: `supports_stream_usage` now means ONE thing on
    all three providers.

    providers.json.example ships it true for ANTHROPIC, so the default
    posture is the checked one -- but a proxy that genuinely omits usage can
    opt out rather than being unable to run.
    """
    monkeypatch.setattr(
        "core.client.load_provider_data",
        lambda: {"ANTHROPIC": {"supports_stream_usage": False}},
    )
    final_message = SimpleNamespace(
        content=[SimpleNamespace(type="text", text="hi")],
        usage=SimpleNamespace(),
    )
    client = _FakeAnthropicClient([_text_event("hi")], final_message)

    resp = _drain(call_model_stream(client, "ANTHROPIC", "m", [], "sys", []))
    assert resp.usage == {"input_tokens": 0, "output_tokens": 0}


# ---------------------------------------------------------------------------
# ---- Google ---------------------------------------------------------------
# ---------------------------------------------------------------------------

class _FakeGoogleModels:
    def __init__(self, chunks):
        self._chunks = chunks

    def generate_content_stream(self, *, model, contents, config=None):
        return iter(self._chunks)


class _FakeGoogleClient:
    def __init__(self, chunks):
        self.models = _FakeGoogleModels(chunks)


def _google_chunk(parts, usage=None):
    cand = SimpleNamespace(content=SimpleNamespace(parts=parts))
    return SimpleNamespace(candidates=[cand], usage_metadata=usage)


def test_stream_google_text_and_function_call(monkeypatch):
    monkeypatch.setattr("core.client.load_provider_data", lambda: {})

    fc = SimpleNamespace(id="g1", name="get_time", args={})
    chunks = [
        _google_chunk([SimpleNamespace(text="The ", function_call=None)]),
        _google_chunk([SimpleNamespace(text="time.", function_call=None),
                       SimpleNamespace(text=None, function_call=fc)]),
        _google_chunk([], usage=SimpleNamespace(
            prompt_token_count=21, candidates_token_count=9)),
    ]
    client = _FakeGoogleClient(chunks)

    resp = _drain(call_model_stream(
        client, "GOOGLE", "m", [], "sys", [],
    ))
    assert resp.text == "The time."
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].name == "get_time"
    assert resp.usage == {"input_tokens": 21, "output_tokens": 9}


def test_stream_google_missing_id_gets_uuid(monkeypatch):
    monkeypatch.setattr("core.client.load_provider_data", lambda: {})

    fc = SimpleNamespace(id=None, name="get_time", args={})
    chunks = [_google_chunk([SimpleNamespace(text=None, function_call=fc)])]
    client = _FakeGoogleClient(chunks)

    resp = _drain(call_model_stream(client, "GOOGLE", "m", [], "sys", []))
    assert resp.tool_calls[0].id  # a UUID was generated, not None


def test_stream_google_d21_raises_on_zero_usage_when_flag_true(monkeypatch):
    monkeypatch.setattr(
        "core.client.load_provider_data",
        lambda: {"GOOGLE": {"supports_stream_usage": True}},
    )
    # No usage_metadata on any chunk -> usage stays zero -> D21 raise.
    chunks = [_google_chunk([SimpleNamespace(text="hi", function_call=None)])]
    client = _FakeGoogleClient(chunks)

    with pytest.raises(RuntimeError, match="without usage"):
        _drain(call_model_stream(client, "GOOGLE", "m", [], "sys", []))


# ---------------------------------------------------------------------------
# ---- OpenAI-compatible ----------------------------------------------------
# ---------------------------------------------------------------------------

class _FakeOpenAICompletions:
    def __init__(self, chunks):
        self._chunks = chunks
        self.last_kwargs = None

    def create(self, **kwargs):
        self.last_kwargs = kwargs
        return iter(self._chunks)


class _FakeOpenAIClient:
    def __init__(self, chunks):
        self.chat = SimpleNamespace(completions=_FakeOpenAICompletions(chunks))


def _oai_delta(content=None, tool_calls=None):
    return SimpleNamespace(content=content, tool_calls=tool_calls)


def _oai_chunk(delta=None, usage=None):
    choices = [SimpleNamespace(delta=delta)] if delta is not None else []
    return SimpleNamespace(choices=choices, usage=usage)


def test_stream_openai_tool_fragment_accumulation(monkeypatch):
    """name AND arguments are split across deltas with the same index and
    must be reassembled (regression for the last-write-wins name bug)."""
    monkeypatch.setattr("core.client.load_provider_data", lambda: {})

    chunks = [
        _oai_chunk(_oai_delta(tool_calls=[SimpleNamespace(
            index=0, id="o1",
            function=SimpleNamespace(name="web_", arguments='{"qu'))])),
        _oai_chunk(_oai_delta(tool_calls=[SimpleNamespace(
            index=0, id=None,
            function=SimpleNamespace(name="search", arguments='ery": "x"}'))])),
        _oai_chunk(None, usage=SimpleNamespace(prompt_tokens=5, completion_tokens=3)),
    ]
    client = _FakeOpenAIClient(chunks)

    resp = _drain(call_model_stream(client, "OPENAI", "m", [], "sys", []))

    assert len(resp.tool_calls) == 1
    tc = resp.tool_calls[0]
    assert tc.id == "o1"
    assert tc.name == "web_search"          # accumulated, not last-write-wins
    assert tc.input == {"query": "x"}       # arguments joined
    assert resp.usage == {"input_tokens": 5, "output_tokens": 3}


def test_stream_openai_missing_ids_get_their_own_uuids(monkeypatch):
    """Two parallel calls and no ids: the Google branch's rule, on the
    branch that was missing it (batch 76).

    A fragment's id starts as "" and is filled only if a delta carries
    one, so a provider that streams parallel calls without ids handed back
    two requests EQUAL on the field everything downstream pairs by --
    `_dispatch_parallel`'s bookkeeping, `_spawn_threads` in the TUI, and
    `parent_call_id` in storage. Distinct is the whole requirement; the
    values themselves are ours.
    """
    monkeypatch.setattr("core.client.load_provider_data", lambda: {})

    chunks = [
        _oai_chunk(_oai_delta(tool_calls=[SimpleNamespace(
            index=i, id=None,
            function=SimpleNamespace(name="get_time", arguments="{}"))]))
        for i in range(2)
    ]
    client = _FakeOpenAIClient(chunks)

    resp = _drain(call_model_stream(client, "OPENAI", "m", [], "sys", []))
    ids = [tc.id for tc in resp.tool_calls]

    assert len(ids) == 2 and all(ids), (
        f"got {ids}; a call with no id of its own still needs one")
    assert len(set(ids)) == 2, (
        f"both calls came back as {ids[0]!r}, so nothing downstream can "
        "tell them apart")


def test_stream_openai_sends_stream_options_only_when_flag_true(monkeypatch):
    monkeypatch.setattr(
        "core.client.load_provider_data",
        lambda: {"OPENAI": {"supports_stream_usage": True}},
    )
    chunks = [_oai_chunk(None, usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1))]
    client = _FakeOpenAIClient(chunks)
    _drain(call_model_stream(client, "OPENAI", "m", [], "sys", []))
    assert client.chat.completions.last_kwargs.get("stream_options") == {"include_usage": True}

    # Flag absent -> no stream_options (so providers that reject it still work).
    monkeypatch.setattr("core.client.load_provider_data", lambda: {})
    client2 = _FakeOpenAIClient([_oai_chunk(_oai_delta(content="x"))])
    _drain(call_model_stream(client2, "OPENAI", "m", [], "sys", []))
    assert "stream_options" not in client2.chat.completions.last_kwargs


def test_stream_openai_d21_raises_on_zero_usage_when_flag_true(monkeypatch):
    monkeypatch.setattr(
        "core.client.load_provider_data",
        lambda: {"OPENAI": {"supports_stream_usage": True}},
    )
    chunks = [_oai_chunk(_oai_delta(content="hi"))]  # no usage chunk
    client = _FakeOpenAIClient(chunks)

    with pytest.raises(RuntimeError, match="without usage"):
        _drain(call_model_stream(client, "OPENAI", "m", [], "sys", []))


def test_stream_openai_no_raise_when_flag_false_and_zero_usage(monkeypatch):
    monkeypatch.setattr("core.client.load_provider_data", lambda: {})
    chunks = [_oai_chunk(_oai_delta(content="hi"))]  # no usage chunk
    client = _FakeOpenAIClient(chunks)

    resp = _drain(call_model_stream(client, "OPENAI", "m", [], "sys", []))
    assert resp.usage == {"input_tokens": 0, "output_tokens": 0}


# ---------------------------------------------------------------------------
# ---- Thinking capture (ROADMAP_v2 §38) ------------------------------------
# ---------------------------------------------------------------------------

class TestThinkingIsCapturedAndKeptOutOfTheAnswer:
    """§38 O1/O3. Reasoning reaches the shells as its own StreamToken and
    NEVER joins the accumulated text.

    The second half is the one worth pinning: folding reasoning into
    `text` would change every ModelResponse these branches produce, put
    thinking into the thread D20 persists, and send it back up the wire on
    the next turn -- which is the whole reason the field is separate
    rather than a formatting convention on token_delta.
    """

    def test_anthropic_yields_thinking_deltas_beside_text(self, monkeypatch):
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        final_message = SimpleNamespace(
            content=[SimpleNamespace(type="text", text="42.")],
            usage=SimpleNamespace(input_tokens=3, output_tokens=2),
        )
        client = _FakeAnthropicClient(
            [_thinking_event("Let me "), _thinking_event("count. "),
             _text_event("42.")],
            final_message)

        tokens = list(call_model_stream(client, "ANTHROPIC", "m", [], "sys", []))

        assert [t.thinking_delta for t in tokens
                if t.thinking_delta is not None] == ["Let me ", "count. "]
        assert [t.text_delta for t in tokens
                if t.text_delta is not None] == ["42."]
        # The answer is read off get_final_message(), so thinking cannot
        # reach it however the deltas interleave.
        assert tokens[-1].final_response.text == "42."

    def test_anthropic_keeps_the_blocks_not_the_streamed_prose(
            self, monkeypatch):
        """§44. The deltas are for the screen; the BLOCKS are what goes
        back to the model, and only the blocks carry the signature it
        verifies. A record rebuilt from the deltas would be unsigned and
        rejected, which is why this reads get_final_message() rather than
        joining what the transcript already has.

        model_dump() rather than a hand-built dict, and the double
        provides one, so the field set that reaches the wire is the field
        set that came off it. test_sdk_conformance.py asks the real SDK
        whether that method and that signature field exist."""
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        block = {"type": "thinking", "thinking": "Let me count.",
                 "signature": "abc123"}
        final_message = SimpleNamespace(
            content=[SimpleNamespace(type="thinking",
                                     model_dump=lambda: dict(block)),
                     SimpleNamespace(type="text", text="42.")],
            usage=SimpleNamespace(input_tokens=3, output_tokens=2),
        )
        client = _FakeAnthropicClient(
            [_thinking_event("Let me count."), _text_event("42.")],
            final_message)

        response = list(call_model_stream(
            client, "ANTHROPIC", "claude-opus-5", [], "sys", []))[-1].final_response

        assert response.thinking == {
            "provider": "ANTHROPIC", "model": "claude-opus-5",
            "blocks": [block]}
        assert response.text == "42.", "the answer is unchanged"

    def test_anthropic_keeps_redacted_thinking_too(self, monkeypatch):
        """Opaque to us and meaningful to the model. Dropping it would
        break a turn that had one, silently, on the next send."""
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        redacted = {"type": "redacted_thinking", "data": "EncryptedBlob=="}
        final_message = SimpleNamespace(
            content=[SimpleNamespace(type="redacted_thinking",
                                     model_dump=lambda: dict(redacted)),
                     SimpleNamespace(type="text", text="ok")],
            usage=SimpleNamespace(input_tokens=1, output_tokens=1),
        )
        client = _FakeAnthropicClient([_text_event("ok")], final_message)

        response = list(call_model_stream(
            client, "ANTHROPIC", "m", [], "sys", []))[-1].final_response

        assert response.thinking["blocks"] == [redacted]

    def test_a_turn_that_did_not_think_records_nothing(self, monkeypatch):
        """None, not an empty envelope: "no reasoning" and "a provider
        that reports none" are one thing, and neither should write a row
        or reach _messages_for_provider with something to skip."""
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        final_message = SimpleNamespace(
            content=[SimpleNamespace(type="text", text="hi")],
            usage=SimpleNamespace(input_tokens=1, output_tokens=1),
        )
        client = _FakeAnthropicClient([_text_event("hi")], final_message)

        response = list(call_model_stream(
            client, "ANTHROPIC", "m", [], "sys", []))[-1].final_response

        assert response.thinking is None

    def test_the_v1_branch_records_one_block_under_its_own_field_name(
            self, monkeypatch):
        """There is no block structure on this wire -- reasoning arrives as
        a flat run of deltas -- so the record is the concatenation, spelled
        after the field the request would use to send it back."""
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        chunks = [
            _oai_chunk(SimpleNamespace(content=None, tool_calls=None,
                                       reasoning_content="Let me ")),
            _oai_chunk(SimpleNamespace(content="A", tool_calls=None,
                                       reasoning_content="count.")),
            _oai_chunk(None, usage=SimpleNamespace(
                prompt_tokens=4, completion_tokens=2)),
        ]

        response = list(call_model_stream(
            _FakeOpenAIClient(chunks), "OPENROUTER", "minimax/minimax-m3",
            [], "sys", []))[-1].final_response

        assert response.thinking == {
            "provider": "OPENROUTER", "model": "minimax/minimax-m3",
            "blocks": [{"type": "reasoning_content",
                        "text": "Let me count."}]}
        assert response.text == "A"

    def test_the_stored_blocks_reach_the_request(self, monkeypatch):
        """The WIRING, not the translation. _messages_for_provider is
        tested directly in test_client_translation.py, and a test there
        cannot see whether call_model_stream actually hands it the model
        and the flag -- passing None for both would leave every one of
        those green while the feature did nothing."""
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        final_message = SimpleNamespace(
            content=[SimpleNamespace(type="text", text="ok")],
            usage=SimpleNamespace(input_tokens=1, output_tokens=1),
        )
        client = _FakeAnthropicClient([_text_event("ok")], final_message)
        history = [
            {"role": "user", "content": "why?"},
            {"role": "assistant", "text": "Because.", "tool_calls": [],
             "thinking": {"provider": "ANTHROPIC", "model": "claude-opus-5",
                          "blocks": [{"type": "thinking", "thinking": "Hmm.",
                                      "signature": "sig"}]}},
            {"role": "user", "content": "and now?"},
        ]

        list(call_model_stream(
            client, "ANTHROPIC", "claude-opus-5", history, "sys", []))

        sent = client.sent[0]["messages"]
        assert sent[1]["content"][0] == {
            "type": "thinking", "thinking": "Hmm.", "signature": "sig"}

    def test_the_v1_flag_is_read_from_providers_json(self, monkeypatch):
        """echoes_reasoning is supports_stream_usage's precedent: a
        per-provider fact that cannot be discovered, so it sits beside the
        endpoint it describes and defaults to the conservative answer."""
        monkeypatch.setattr("core.client.load_provider_data", lambda: {
            "OPENROUTER": {"echoes_reasoning": True}})
        chunks = [
            _oai_chunk(SimpleNamespace(content="ok", tool_calls=None)),
        ]
        client = _FakeOpenAIClient(chunks)
        history = [
            {"role": "user", "content": "why?"},
            {"role": "assistant", "text": "Because.", "tool_calls": [],
             "thinking": {"provider": "OPENROUTER", "model": "m",
                          "blocks": [{"type": "reasoning_content",
                                      "text": "Hmm."}]}},
            {"role": "user", "content": "and now?"},
        ]

        list(call_model_stream(client, "OPENROUTER", "m", history, "sys", []))

        # The system prompt is messages[0] on this branch, so the assistant
        # turn is index 2.
        sent = client.chat.completions.last_kwargs["messages"]
        assert sent[2]["reasoning_content"] == "Hmm."

    def test_anthropic_ignores_event_kinds_it_does_not_render(self, monkeypatch):
        """The SDK emits signature, content_block_stop and message_stop
        events on the same iterator. Reading `type` rather than assuming a
        shape is what keeps an unknown kind inert instead of an
        AttributeError out of the generator."""
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        final_message = SimpleNamespace(
            content=[SimpleNamespace(type="text", text="hi")],
            usage=SimpleNamespace(input_tokens=1, output_tokens=1),
        )
        client = _FakeAnthropicClient(
            [SimpleNamespace(type="message_start"),
             _text_event("hi"),
             SimpleNamespace(type="signature", signature="sig"),
             SimpleNamespace(type="content_block_stop"),
             SimpleNamespace(type="message_stop")],
            final_message)

        tokens = list(call_model_stream(client, "ANTHROPIC", "m", [], "sys", []))

        assert [t.text_delta for t in tokens if t.text_delta is not None] == ["hi"]
        assert [t.thinking_delta for t in tokens
                if t.thinking_delta is not None] == []

    @pytest.mark.parametrize("field", ["reasoning_content", "reasoning"])
    def test_openai_compatible_reads_either_reasoning_field(
            self, monkeypatch, field):
        """There is no standard name: DeepSeek/Qwen/Z.AI send
        `reasoning_content`, OpenRouter and Groq send `reasoning`, and
        OpenAI's own endpoint sends neither. Both are read because both
        are live conventions, and ChoiceDelta being extra="allow" is what
        makes either arrive as a real attribute."""
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        delta = SimpleNamespace(content="A", tool_calls=None, **{field: "why"})
        chunks = [
            _oai_chunk(delta),
            _oai_chunk(None, usage=SimpleNamespace(
                prompt_tokens=4, completion_tokens=2)),
        ]
        client = _FakeOpenAIClient(chunks)

        tokens = list(call_model_stream(client, "DEEPSEEK", "m", [], "sys", []))

        # When one delta carries both, the answer must follow the last
        # reasoning fragment or the transcript opens a second span (#372).
        assert [(t.thinking_delta, t.text_delta) for t in tokens[:-1]] == [
            ("why", None), (None, "A")]
        assert tokens[-1].final_response.text == "A"

    def test_openai_reasoning_never_joins_the_answer_text(self, monkeypatch):
        """A reasoning-only chunk (no content) must contribute nothing to
        `text`. This is the mutation that would look green everywhere else:
        appending to text_parts renders identically in a transcript and is
        wrong in the thread."""
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        chunks = [
            _oai_chunk(SimpleNamespace(
                content=None, tool_calls=None, reasoning_content="thinking…")),
            _oai_chunk(_oai_delta(content="answer")),
            _oai_chunk(None, usage=SimpleNamespace(
                prompt_tokens=4, completion_tokens=2)),
        ]
        client = _FakeOpenAIClient(chunks)

        resp = _drain(call_model_stream(client, "QWEN", "m", [], "sys", []))
        assert resp.text == "answer"

    def test_openai_ignores_a_non_string_reasoning_field(self, monkeypatch):
        """`reasoning` is an OBJECT on some providers' non-streaming
        responses. isinstance rather than truthiness, so a shape this code
        cannot render is skipped instead of stringified into the
        transcript."""
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        chunks = [
            _oai_chunk(SimpleNamespace(
                content="x", tool_calls=None,
                reasoning=SimpleNamespace(summary="nope"))),
            _oai_chunk(None, usage=SimpleNamespace(
                prompt_tokens=1, completion_tokens=1)),
        ]
        client = _FakeOpenAIClient(chunks)

        tokens = list(call_model_stream(client, "OPENROUTER", "m", [], "sys", []))
        assert [t.thinking_delta for t in tokens
                if t.thinking_delta is not None] == []

    def test_google_is_deliberately_untouched(self, monkeypatch):
        """§38 O2. GOOGLE's request does not ask for thought summaries, so
        no thought parts arrive and nothing is yielded. Pinned because the
        obvious "completion" of this feature is to set include_thoughts,
        which changes a verified provider's wire request and bills the
        summaries -- an owner decision, not a gap."""
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        chunks = [
            _google_chunk([SimpleNamespace(text="hi", function_call=None)]),
            _google_chunk([], usage=SimpleNamespace(
                prompt_token_count=2, candidates_token_count=1)),
        ]
        client = _FakeGoogleClient(chunks)

        tokens = list(call_model_stream(client, "GOOGLE", "m", [], "sys", []))
        assert [t.thinking_delta for t in tokens
                if t.thinking_delta is not None] == []


# ---------------------------------------------------------------------------
# ---- A count that is PRESENT and not a number (S10-04, batch 147) ---------
# ---------------------------------------------------------------------------
# Every D21 case above omits the usage object, which is the one shape for
# which `getattr(obj, field, 0)` fires its default -- so all three branches
# could ship a read that returns None for a usage object that IS there, and
# the suite stayed green. What reaches the loop is then
# `None + None` three layers from the cause.
#
# The three SDKs get there for different reasons, and only one of them is
# visible in a type annotation (see `_token_count`'s docstring, and
# test_sdk_conformance.py, which asks the real packages):
#
#   google-genai  every usage field is Optional[int] = None, and a bare
#                 usage object is truthy.
#   anthropic     `int`, required -- and parsed with pydantic's construct(),
#   openai        which skips validation.
#
# So the shape below is not a hypothetical for two of the three: it is what
# a proxy omitting one count hands to a pinned SDK that will not refuse it.


class TestACountThatIsPresentAndNotANumber:

    def test_google_raises_and_names_the_missing_count(self, monkeypatch):
        """A `usageMetadata` carrying `promptTokenCount` and not
        `candidatesTokenCount` -- the shape a blocked or
        all-thought-tokens completion produces."""
        monkeypatch.setattr(
            "core.client.load_provider_data",
            lambda: {"GOOGLE": {"supports_stream_usage": True}})
        chunks = [_google_chunk(
            [SimpleNamespace(text="hi", function_call=None)],
            usage=SimpleNamespace(prompt_token_count=11,
                                  candidates_token_count=None))]

        with pytest.raises(RuntimeError, match="output_tokens") as caught:
            _drain(call_model_stream(_FakeGoogleClient(chunks), "GOOGLE",
                                     "m", [], "sys", []))
        # A DIFFERENT message from the nothing-at-all case, which is the
        # point of having two: this one a reader cannot diagnose from the
        # other, because something WAS reported.
        assert "without usage data" not in str(caught.value)

    def test_the_two_messages_stay_distinguishable(self, monkeypatch):
        """The nothing-at-all wording is kept verbatim, so the guards that
        match on it keep their meaning (two tests above do)."""
        monkeypatch.setattr(
            "core.client.load_provider_data",
            lambda: {"GOOGLE": {"supports_stream_usage": True}})
        chunks = [_google_chunk(
            [SimpleNamespace(text="hi", function_call=None)],
            usage=SimpleNamespace(prompt_token_count=None,
                                  candidates_token_count=None))]

        with pytest.raises(RuntimeError, match="without usage data"):
            _drain(call_model_stream(_FakeGoogleClient(chunks), "GOOGLE",
                                     "m", [], "sys", []))

    def test_google_coerces_rather_than_raising_when_the_flag_is_false(
            self, monkeypatch):
        """The flag is the provider's own statement that it reports usage,
        so without it a missing count is not a broken promise -- and 0 is
        the answer the branch always meant to give. This is the half that
        keeps a run possible against a provider that genuinely omits one
        count."""
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        chunks = [_google_chunk(
            [SimpleNamespace(text="hi", function_call=None)],
            usage=SimpleNamespace(prompt_token_count=11,
                                  candidates_token_count=None))]

        resp = _drain(call_model_stream(_FakeGoogleClient(chunks), "GOOGLE",
                                        "m", [], "sys", []))
        # Two ints, always -- which is what makes a belt in core/loop.py
        # unnecessary rather than merely unfashionable.
        assert resp.usage == {"input_tokens": 11, "output_tokens": 0}

    def test_anthropic_is_not_exempt_despite_an_int_annotation(
            self, monkeypatch):
        """The branch nobody suspected, and the reason the fix is one
        reader for three branches rather than a line in the Google one.

        `anthropic.types.Usage.input_tokens` is annotated `int` and
        REQUIRED -- which is a statement about what the server promises,
        not about what the object holds: the SDK parses wire JSON with
        construct(), and its own stream accumulator guards `input_tokens`
        with `is not None` against that same annotation. Pinned against
        the real package in test_sdk_conformance.py.

        TWO ARMS, and the second one exists because the first could not
        discriminate -- found by this batch's mutation pass. Reverting THIS
        branch's read to `getattr(obj, field, 0)` left the None arm green,
        because None is None wherever it is read and `_stream_usage` catches
        it either way: that arm proves the composition, not the branch. A
        value that is present and not a number but not None is what isolates
        the read, and `True` is one -- a bool is an int instance in Python,
        so `getattr` hands it through as a token count and `_token_count`
        does not.
        """
        monkeypatch.setattr(
            "core.client.load_provider_data",
            lambda: {"ANTHROPIC": {"supports_stream_usage": True}})

        def drive(usage):
            final_message = SimpleNamespace(
                content=[SimpleNamespace(type="text", text="hi")],
                usage=usage)
            client = _FakeAnthropicClient([_text_event("hi")], final_message)
            return _drain(call_model_stream(client, "ANTHROPIC", "m", [],
                                            "sys", []))

        # The REACHABLE arm: a count the wire omitted.
        with pytest.raises(RuntimeError, match="input_tokens"):
            drive(SimpleNamespace(input_tokens=None, output_tokens=7))

        # The ISOLATING arm: only this branch's own read can reject it.
        with pytest.raises(RuntimeError, match="output_tokens"):
            drive(SimpleNamespace(input_tokens=11, output_tokens=True))

    def test_openai_is_not_exempt_either(self, monkeypatch):
        """Both arms, for the reason the ANTHROPIC test above states."""
        monkeypatch.setattr(
            "core.client.load_provider_data",
            lambda: {"OPENAI": {"supports_stream_usage": True}})

        def drive(usage):
            chunks = [_oai_chunk(_oai_delta(content="hi")),
                      _oai_chunk(None, usage=usage)]
            return _drain(call_model_stream(_FakeOpenAIClient(chunks),
                                            "OPENAI", "m", [], "sys", []))

        with pytest.raises(RuntimeError, match="output_tokens"):
            drive(SimpleNamespace(prompt_tokens=5, completion_tokens=None))

        with pytest.raises(RuntimeError, match="output_tokens"):
            drive(SimpleNamespace(prompt_tokens=5, completion_tokens=True))

    def test_a_later_chunk_without_a_count_keeps_the_one_reported(
            self, monkeypatch):
        """`if usage_meta:` used to overwrite both counts with whatever the
        newest chunk held, None included. Reported beats unreported
        whatever the order, which is the only rule that does not depend on
        which chunk the provider chose to put its totals on."""
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        chunks = [
            _google_chunk([SimpleNamespace(text="hi", function_call=None)],
                          usage=SimpleNamespace(prompt_token_count=11,
                                                candidates_token_count=7)),
            # A trailing chunk that carries a usage object and no counts.
            _google_chunk([], usage=SimpleNamespace(
                prompt_token_count=None, candidates_token_count=None)),
        ]

        resp = _drain(call_model_stream(_FakeGoogleClient(chunks), "GOOGLE",
                                        "m", [], "sys", []))
        assert resp.usage == {"input_tokens": 11, "output_tokens": 7}

    @pytest.mark.parametrize("value", [True, False, "11", 11.5, -1, object()])
    def test_present_is_not_usable(self, value, monkeypatch):
        """`_record_window`'s rule, applied to the other nullable figure
        these SDKs carry. A bool is an int in Python and `True` is not a
        token count; a float, a string and a negative are not counts
        either. Each is treated as absent, which under the flag raises
        rather than being accumulated."""
        monkeypatch.setattr(
            "core.client.load_provider_data",
            lambda: {"GOOGLE": {"supports_stream_usage": True}})
        chunks = [_google_chunk(
            [SimpleNamespace(text="hi", function_call=None)],
            usage=SimpleNamespace(prompt_token_count=11,
                                  candidates_token_count=value))]

        with pytest.raises(RuntimeError, match="output_tokens"):
            _drain(call_model_stream(_FakeGoogleClient(chunks), "GOOGLE",
                                     "m", [], "sys", []))

    def test_a_reported_zero_is_a_number_and_passes(self, monkeypatch):
        """The control for the test above, and the discrimination the
        coercion exists to preserve: an explicit zero is a count. It is
        only `input == 0 AND output == 0` that D21 has ever refused, and
        that rule is unchanged."""
        monkeypatch.setattr(
            "core.client.load_provider_data",
            lambda: {"GOOGLE": {"supports_stream_usage": True}})
        chunks = [_google_chunk(
            [SimpleNamespace(text="hi", function_call=None)],
            usage=SimpleNamespace(prompt_token_count=11,
                                  candidates_token_count=0))]

        resp = _drain(call_model_stream(_FakeGoogleClient(chunks), "GOOGLE",
                                        "m", [], "sys", []))
        assert resp.usage == {"input_tokens": 11, "output_tokens": 0}


# ---------------------------------------------------------------------------
# ---- ROADMAP_v3 §97: cache counts, thoughts, and the counts not sent -------
# ---------------------------------------------------------------------------

class TestGoogleThoughtsAreOutput:
    """§97 UF2. `candidates_token_count` leaves the model's thoughts out
    (the SDK's own `total_token_count` adds them separately), so a thinking
    model's output, its rate and `billed` all read short by them."""

    def test_thoughts_join_the_candidates(self, monkeypatch):
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        chunks = [_google_chunk(
            [SimpleNamespace(text="hi", function_call=None)],
            usage=SimpleNamespace(prompt_token_count=21,
                                  candidates_token_count=9,
                                  thoughts_token_count=30))]
        resp = _drain(call_model_stream(_FakeGoogleClient(chunks), "GOOGLE",
                                        "m", [], "sys", []))
        assert resp.usage == {"input_tokens": 21, "output_tokens": 39}

    def test_a_reply_that_was_all_thoughts_is_not_a_missing_count(
            self, monkeypatch):
        """Under the flag, candidates absent and thoughts reported is a
        count, not D21's broken promise: the model wrote thoughts."""
        monkeypatch.setattr(
            "core.client.load_provider_data",
            lambda: {"GOOGLE": {"supports_stream_usage": True}})
        chunks = [_google_chunk(
            [], usage=SimpleNamespace(prompt_token_count=21,
                                      candidates_token_count=None,
                                      thoughts_token_count=12))]
        resp = _drain(call_model_stream(_FakeGoogleClient(chunks), "GOOGLE",
                                        "m", [], "sys", []))
        assert resp.usage == {"input_tokens": 21, "output_tokens": 12}
        assert resp.usage_unreported == ()

    def test_each_count_keeps_its_own_last_report(self, monkeypatch):
        """Batch 147's per-field rule, per field still: a later chunk that
        carries the candidates and not the thoughts keeps the thoughts."""
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        chunks = [
            _google_chunk([], usage=SimpleNamespace(
                prompt_token_count=21, thoughts_token_count=30)),
            _google_chunk([SimpleNamespace(text="hi", function_call=None)],
                          usage=SimpleNamespace(prompt_token_count=21,
                                                candidates_token_count=9)),
        ]
        resp = _drain(call_model_stream(_FakeGoogleClient(chunks), "GOOGLE",
                                        "m", [], "sys", []))
        assert resp.usage["output_tokens"] == 39


class TestCacheCountsComeThroughAsReported:
    """§97 UF4 and UF5. Each branch reads its SDK's cache fields under one
    spelling, keeps them only when sent, and makes `input_tokens` the whole
    prompt where its SDK reports the cached part apart."""

    def test_the_anthropic_branch_adds_its_cache_into_input(
            self, monkeypatch):
        """UF5, the owner's choice: this SDK's `input_tokens` excludes the
        cache, so `billed`, `ctx` and the trigger read short without it."""
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        final_message = SimpleNamespace(
            content=[SimpleNamespace(type="text", text="ok")],
            usage=SimpleNamespace(input_tokens=2_000, output_tokens=7,
                                  cache_read_input_tokens=90_000,
                                  cache_creation_input_tokens=500))
        resp = _drain(call_model_stream(
            _FakeAnthropicClient([_text_event("ok")], final_message),
            "ANTHROPIC", "m", [], "sys", []))
        assert resp.usage == {"input_tokens": 92_500, "output_tokens": 7,
                              "cache_read_tokens": 90_000,
                              "cache_write_tokens": 500}

    def test_no_cache_fields_leave_the_usage_as_it_was(self, monkeypatch):
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        final_message = SimpleNamespace(
            content=[SimpleNamespace(type="text", text="ok")],
            usage=SimpleNamespace(input_tokens=11, output_tokens=7,
                                  cache_read_input_tokens=None,
                                  cache_creation_input_tokens=None))
        resp = _drain(call_model_stream(
            _FakeAnthropicClient([_text_event("ok")], final_message),
            "ANTHROPIC", "m", [], "sys", []))
        assert resp.usage == {"input_tokens": 11, "output_tokens": 7}

    def test_a_cache_count_alone_is_not_an_input_count(self, monkeypatch):
        """UF5 adds to a reported input, never in place of one: D21 judges
        a missing input, and a cache figure must not hide that."""
        monkeypatch.setattr(
            "core.client.load_provider_data",
            lambda: {"ANTHROPIC": {"supports_stream_usage": True}})
        final_message = SimpleNamespace(
            content=[SimpleNamespace(type="text", text="ok")],
            usage=SimpleNamespace(input_tokens=None, output_tokens=7,
                                  cache_read_input_tokens=90_000))
        with pytest.raises(RuntimeError, match="input_tokens"):
            _drain(call_model_stream(
                _FakeAnthropicClient([_text_event("ok")], final_message),
                "ANTHROPIC", "m", [], "sys", []))

    def test_the_google_branch_reports_its_cached_content(
            self, monkeypatch):
        """Part of `prompt_token_count` already, so input is unchanged."""
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        chunks = [_google_chunk(
            [SimpleNamespace(text="hi", function_call=None)],
            usage=SimpleNamespace(prompt_token_count=21,
                                  candidates_token_count=9,
                                  cached_content_token_count=16))]
        resp = _drain(call_model_stream(_FakeGoogleClient(chunks), "GOOGLE",
                                        "m", [], "sys", []))
        assert resp.usage == {"input_tokens": 21, "output_tokens": 9,
                              "cache_read_tokens": 16}

    def test_the_openai_compatible_branch_reports_its_prompt_details(
            self, monkeypatch):
        """Part of `prompt_tokens` already, so input is unchanged."""
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        chunks = [
            _oai_chunk(_oai_delta(content="hi")),
            _oai_chunk(None, usage=SimpleNamespace(
                prompt_tokens=50, completion_tokens=3,
                prompt_tokens_details=SimpleNamespace(
                    cached_tokens=40, cache_write_tokens=6))),
        ]
        resp = _drain(call_model_stream(_FakeOpenAIClient(chunks), "OPENAI",
                                        "m", [], "sys", []))
        assert resp.usage == {"input_tokens": 50, "output_tokens": 3,
                              "cache_read_tokens": 40,
                              "cache_write_tokens": 6}

    def test_a_provider_with_no_prompt_details_reports_no_cache(
            self, monkeypatch):
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        chunks = [_oai_chunk(None, usage=SimpleNamespace(
            prompt_tokens=50, completion_tokens=3,
            prompt_tokens_details=None))]
        resp = _drain(call_model_stream(_FakeOpenAIClient(chunks), "OPENAI",
                                        "m", [], "sys", []))
        assert resp.usage == {"input_tokens": 50, "output_tokens": 3}


class TestTheCountsD21CoercedAreNamed:
    """§97 UF4. With the flag false, `_stream_usage` makes an unreported
    count a 0 for the loop's arithmetic; `usage_unreported` names each, so
    `/usage` can say "not reported" instead of printing the zero."""

    def test_a_stream_that_reported_nothing_names_both(self, monkeypatch):
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        chunks = [_oai_chunk(_oai_delta(content="hi"))]
        resp = _drain(call_model_stream(_FakeOpenAIClient(chunks), "OPENAI",
                                        "m", [], "sys", []))
        assert resp.usage == {"input_tokens": 0, "output_tokens": 0}
        assert resp.usage_unreported == ("input_tokens", "output_tokens")

    def test_a_partial_report_names_only_the_missing_count(
            self, monkeypatch):
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        chunks = [_google_chunk(
            [SimpleNamespace(text="hi", function_call=None)],
            usage=SimpleNamespace(prompt_token_count=11,
                                  candidates_token_count=None))]
        resp = _drain(call_model_stream(_FakeGoogleClient(chunks), "GOOGLE",
                                        "m", [], "sys", []))
        assert resp.usage_unreported == ("output_tokens",)

    def test_a_full_report_names_nothing(self, monkeypatch):
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        final_message = SimpleNamespace(
            content=[SimpleNamespace(type="text", text="ok")],
            usage=SimpleNamespace(input_tokens=11, output_tokens=7))
        resp = _drain(call_model_stream(
            _FakeAnthropicClient([_text_event("ok")], final_message),
            "ANTHROPIC", "m", [], "sys", []))
        assert resp.usage_unreported == ()

    def test_the_anthropic_branch_names_them_too(self, monkeypatch):
        monkeypatch.setattr("core.client.load_provider_data", lambda: {})
        final_message = SimpleNamespace(
            content=[SimpleNamespace(type="text", text="ok")], usage=None)
        resp = _drain(call_model_stream(
            _FakeAnthropicClient([_text_event("ok")], final_message),
            "ANTHROPIC", "m", [], "sys", []))
        assert resp.usage == {"input_tokens": 0, "output_tokens": 0}
        assert resp.usage_unreported == ("input_tokens", "output_tokens")
