"""
Root conftest.py -- runs before pytest collects any test module.

Injects fake `openai`, `anthropic`, `google`, `google.genai`, `sqlmodel`,
`httpx`, `ddgs` and `markitdown` modules into `sys.modules` BEFORE any test
module imports a project module that would, in turn, import the real SDK.

`markitdown` is the one in that list that is not an SDK: it is an optional
extra since #144, and it is stubbed for the same reason as the rest. It was
missing from this sentence until batch 151, which matters because
of what the paragraph two below is -- a `NOT faked, by explicit decision`
list, which makes this one read as the complete set rather than as an
example. `test_the_root_conftest_header_names_every_module_it_stubs` reads
this list back and compares it against what `_install_fake_sdks` assigns.

Why we fake these and not others:
  - openai / anthropic / google.genai: real ones require live network +
    credentials. The whole point of ROADMAP §4 is "zero network, zero real
    API keys". The fakes match the EXACT call surfaces core/client.py
    uses (see that file's call_model branch), nothing more.
  - sqlmodel: real sqlmodel needs sqlalchemy + creates a real engine.
    For tests that don't care about persistence this is overhead; for
    tests that DO (test_memory_write_through) the per-test fixtures
    swap the fake back out for the real one against a tmp_path DB.
  - httpx / ddgs: real ones reach the network. web_search and arxiv
    tools import these at module top; if a test imports tools.registry
    (which imports every tool), these get pulled in transitively.

NOT faked, by explicit decision (see plan discussion):
  - pydantic: pure-Python, no network/auth/IO. Math tools need real
    validation (Field, Literal, field_validator) to compute real
    results in test_math_tools.py.
  - sympy: pure-Python symbolic math. test_math_tools exercises real
    computation against exact answers; faking sympy would defeat the
    point of the suite.

CONVENTION THAT EXISTS BUT ISN'T TESTABLE FROM CODE: a top-level file
named `logging.py` once shadowed Python's own stdlib `logging` (see
ARCHITECTURE.md §11). The suite does NOT defend against this -- it
can't easily, since the failure mode is "Python imports the wrong
file at startup" and that happens before any test runs. If a regression
appears (tool warnings vanish from output despite being emitted), check
this first.

SECOND JOB SINCE BATCH 109: this file decides how many workers `-n auto`
spends, which has to be here rather than in `tests/conftest.py` -- see the
section at the bottom. (It also gave each worker its own matplotlib cache
until batch 212 removed matplotlib.)

THIRD JOB SINCE BATCH 243: every test process runs with HOME and
USERPROFILE pointing at a throwaway folder of its own, set here because
this is the one file that runs before any project module is imported --
see "A throwaway home" below, and `tests/conftest.py`'s
`nothing_written_to_home`, which fails a test that leaves anything in it.

FOURTH JOB SINCE BATCH 257: every test process sees a truecolour terminal,
whatever TERM the machine has -- see "One colour depth" below.
"""

import atexit
import os
import shutil
import site
import sys
import tempfile
import types

# ---------------------------------------------------------------------------
# ---- Fake openai ---------------------------------------------------------
# ---------------------------------------------------------------------------

class _FakeOpenAIChoice:
    def __init__(self, text="", tool_calls=None):
        self.message = types.SimpleNamespace(
            content=text,
            tool_calls=tool_calls or [],
        )


class _FakeOpenAIResponse:
    def __init__(self, text="", tool_calls=None, usage=None):
        self.choices = [_FakeOpenAIChoice(text=text, tool_calls=tool_calls)]
        self.usage = types.SimpleNamespace(
            prompt_tokens=(usage or {}).get("input_tokens", 0),
            completion_tokens=(usage or {}).get("output_tokens", 0),
        )


class _FakeOpenAICompletions:
    """Fake of client.chat.completions on the OpenAI SDK."""

    def __init__(self):
        # Tests set this via monkeypatch on the singleton instance to
        # queue canned responses; default returns empty text.
        self._responses = []

    def set_responses(self, responses):
        """responses: list of _FakeOpenAIResponse. Popped in order."""
        self._responses = list(responses)

    def create(self, **kwargs):
        if self._responses:
            return self._responses.pop(0)
        return _FakeOpenAIResponse(text="")


class _FakeOpenAIChat:
    def __init__(self):
        self.completions = _FakeOpenAICompletions()


class _FakeModelInfo:
    """What a `models.retrieve` / `models.get` returns.

    Mirrors the ONE property core/client.py:context_window_for depends on
    across three real SDKs: a declared field if the SDK models it, and
    `.model_extra` for a provider field it does not. openai.types.Model is
    declared extra="allow", which is what makes that reachable and is
    pinned in test_sdk_conformance.py.

    Reports NOTHING by default, deliberately -- that is OpenAI's, DeepSeek's
    and Perplexity's real behaviour, and it keeps every pre-existing test on
    the static-table path it was written against. A test that wants the
    query to answer says so.
    """

    def __init__(self, capabilities=None, model_extra=None, **fields):
        self.capabilities = capabilities
        self.model_extra = dict(model_extra or {})
        for name, value in fields.items():
            setattr(self, name, value)


class _FakeModels:
    """A settable `models` endpoint for the OpenAI and Anthropic fakes.

    EXISTS BECAUSE OF #35. `_FakeAnthropicClient` had no `.models` at all,
    so core/client.py's capability query raised AttributeError, was caught
    by its own `except Exception`, and fell back silently -- with the suite
    green. Any second query copying that shape would have hidden the same
    way, so the fakes now carry the surface the real SDKs expose.
    """

    def __init__(self):
        self._info = None
        # The per-request options each lookup was sent with, in order
        # (ROADMAP_v3 §102, MW2: a lookup waits 30 s, not the call's 600).
        self.options = []

    def set_info(self, info):
        self._info = info

    def retrieve(self, model, **options):
        self.options.append(("retrieve", options))
        return self._info if self._info is not None else _FakeModelInfo()

    def get(self, *, model, config=None):
        self.options.append(("get", {"config": config}))
        return self._info if self._info is not None else _FakeModelInfo()

    def list(self, **options):
        self.options.append(("list", options))
        return types.SimpleNamespace(data=[])


class _FakeOpenAIResponses:
    """Fake of client.responses on the OpenAI SDK (ROADMAP_v3 §83).

    `create` records the request and returns the next queued stream -- a
    list of events, iterated -- or raises it when an exception was queued.
    An empty queue answers an empty stream, which `_stream_usage` then
    judges like any stream that carried no usage.
    """

    def __init__(self):
        self._streams = []
        self.requests = []

    def set_streams(self, streams):
        self._streams = list(streams)

    def create(self, **kwargs):
        self.requests.append(kwargs)
        stream = self._streams.pop(0) if self._streams else []
        if isinstance(stream, BaseException):
            raise stream
        return iter(stream)


class _FakeOpenAIClient:
    """Fake of OpenAI(...) construction. Returns a client with .chat, a
    .models endpoint that reports no context window by default, and the
    Responses surface §83's plan path uses: .responses and a raw .get.

    The constructor's keywords are KEPT, because what the plan's client is
    built with -- a key function, no SDK retries -- is a decision (CG21)."""

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.api_key = "" if callable(kwargs.get("api_key")) \
            else kwargs.get("api_key", "")
        self.chat = _FakeOpenAIChat()
        self.models = _FakeModels()
        self.responses = _FakeOpenAIResponses()
        self.listing = {"models": []}

    def get(self, path, *, cast_to=None, **_options):
        return self.listing


def _build_fake_openai_module():
    mod = types.ModuleType("openai")

    class _OpenAI(_FakeOpenAIClient):
        pass

    class _APIError(Exception):
        pass

    mod.OpenAI = _OpenAI
    mod.APIError = _APIError
    return mod


# ---------------------------------------------------------------------------
# ---- Fake anthropic ------------------------------------------------------
# ---------------------------------------------------------------------------

class _FakeAnthropicContentBlock:
    """Mimics the objects returned in Anthropic's response.content list.
    Each block has a `.type` and either `.text` (for text blocks) or
    `.id` + `.name` + `.input` (for tool_use blocks)."""

    def __init__(self, block_type, text=None, tool_id=None, name=None, input=None):
        self.type = block_type
        if text is not None:
            self.text = text
        if tool_id is not None:
            self.id = tool_id
        if name is not None:
            self.name = name
        if input is not None:
            self.input = input


class _FakeAnthropicResponse:
    def __init__(self, content_blocks=None, usage=None):
        self.content = content_blocks or []
        u = usage or {}
        self.usage = types.SimpleNamespace(
            input_tokens=u.get("input_tokens", 0),
            output_tokens=u.get("output_tokens", 0),
        )


class _FakeAnthropicMessages:
    def __init__(self):
        self._responses = []

    def set_responses(self, responses):
        self._responses = list(responses)

    def create(self, **kwargs):
        if self._responses:
            return self._responses.pop(0)
        return _FakeAnthropicResponse(content_blocks=[])


class _FakeAnthropicClient:
    def __init__(self, **kwargs):
        self.messages = _FakeAnthropicMessages()
        # See _FakeModels: the absence of this attribute is how #35 stayed
        # invisible for the whole life of the effort query.
        self.models = _FakeModels()


def _build_fake_anthropic_module():
    mod = types.ModuleType("anthropic")

    class _Anthropic(_FakeAnthropicClient):
        pass

    mod.Anthropic = _Anthropic
    return mod


# ---------------------------------------------------------------------------
# ---- Fake google.genai ---------------------------------------------------
# ---------------------------------------------------------------------------

def _build_fake_google_module():
    """Two-level fake: `google` and `google.genai`. Includes a `types`
    submodule with the classes core/client.py's GOOGLE branch constructs
    (Tool, FunctionDeclaration, FunctionCall, FunctionResponse, Part, Blob,
    Content, GenerateContentConfig) and a fake `models.generate_content`
    on the client so call_model's GOOGLE branch can be tested offline."""

    google_mod = types.ModuleType("google")
    genai_mod = types.ModuleType("google.genai")

    # ---- Fake types submodule -------------------------------------------
    types_mod = types.ModuleType("google.genai.types")

    class _FakeFunctionDeclaration:
        def __init__(self, name=None, description=None, parameters=None, **kw):
            self.name = name
            self.description = description
            self.parameters = parameters

    class _FakeTool:
        def __init__(self, function_declarations=None, **kw):
            self.function_declarations = function_declarations or []

    class _FakeFunctionCall:
        def __init__(self, name=None, args=None, id=None, **kw):
            self.name = name
            self.args = args
            self.id = id

    class _FakeFunctionResponse:
        def __init__(self, name=None, response=None, id=None, **kw):
            self.name = name
            self.response = response
            self.id = id

    class _FakeBlob:
        """ROADMAP_v3 §81 (IM9): `data` is bytes, as on the pinned Blob."""

        def __init__(self, mime_type=None, data=None, **kw):
            self.mime_type = mime_type
            self.data = data

    class _FakePart:
        def __init__(self, text=None, function_call=None, function_response=None,
                     thought_signature=None, inline_data=None, **kw):
            self.text = text
            self.function_call = function_call
            self.function_response = function_response
            # ROADMAP_v3 §82 (GS2): bytes, as on the pinned Part.
            self.thought_signature = thought_signature
            self.inline_data = inline_data

    class _FakeContent:
        def __init__(self, role=None, parts=None, **kw):
            self.role = role
            self.parts = parts or []

    class _FakeGenerateContentConfig:
        def __init__(self, system_instruction=None, tools=None, max_output_tokens=None,
                     temperature=None, thinking_config=None, **kw):
            self.system_instruction = system_instruction
            self.tools = tools
            self.max_output_tokens = max_output_tokens
            self.temperature = temperature
            self.thinking_config = thinking_config

    class _FakeThinkingConfig:
        """Mirrors the REAL google-genai's ThinkingConfig on the pinned
        2.29.0: `include_thoughts`, `thinking_budget` and `thinking_level`.
        The old pin (1.0.0) carried only `include_thoughts`, which is why
        core.client._google_supports_thinking_budget() exists -- the gate
        that keeps §16 from sending a field the installed SDK cannot carry.
        Tests reach its other side by patching it."""

        model_fields = {"include_thoughts": None, "thinking_budget": None,
                        "thinking_level": None}

        def __init__(self, include_thoughts=None, thinking_budget=None,
                     thinking_level=None, **kw):
            self.include_thoughts = include_thoughts
            self.thinking_budget = thinking_budget
            self.thinking_level = thinking_level

    class _FakeSchemaField:
        """Just the `.alias` that `_google_schema_keys` reads."""

        def __init__(self, alias=None):
            self.alias = alias

    class _FakeSchema:
        """`types.Schema`, faithful in the ONE respect production depends on:
        the set of keys it can carry.

        `core/client.py`'s `_google_schema_keys` reads `model_fields` (and
        each field's camelCase `alias`) to decide which JSON Schema keys the
        pinned SDK can accept, because the real `Schema` is `extra="forbid"`
        and a key it has no field for is a `ValidationError` rather than
        something ignored (batch 132). A fake with no `Schema` at all made
        that an `AttributeError`, and a fake with an EMPTY field set would be
        worse -- the reduction would strip every key and the tests here would
        pass against schemas that are not what production sends.

        These are the 25 fields of `google-genai==2.29.0` (1.0.0 had 22;
        `additional_properties`, `defs` and `ref` arrived since). The alias
        is the camelCase spelling, which is how JSON Schema writes them and
        is the half that makes `anyOf` recognisable at all. This fake is NOT
        `extra="forbid"` and does not validate -- it cannot, and that is what
        `tests/test_sdk_conformance.py` drives the REAL package for.
        """

        _NAMES = (
            "additional_properties", "any_of", "default", "defs",
            "description", "enum", "example", "format",
            "items", "max_items", "max_length", "max_properties", "maximum",
            "min_items", "min_length", "min_properties", "minimum",
            "nullable", "pattern", "properties", "property_ordering", "ref",
            "required", "title", "type",
        )

        model_fields = {
            name: _FakeSchemaField(
                alias=name.split("_")[0] + "".join(
                    part.title() for part in name.split("_")[1:]))
            for name in _NAMES
        }

        def __init__(self, **kw):
            for key, value in kw.items():
                setattr(self, key, value)

    types_mod.Schema = _FakeSchema
    types_mod.ThinkingConfig = _FakeThinkingConfig
    types_mod.FunctionDeclaration = _FakeFunctionDeclaration
    types_mod.Tool = _FakeTool
    types_mod.FunctionCall = _FakeFunctionCall
    types_mod.FunctionResponse = _FakeFunctionResponse
    types_mod.Part = _FakePart
    types_mod.Blob = _FakeBlob
    types_mod.Content = _FakeContent
    types_mod.GenerateContentConfig = _FakeGenerateContentConfig

    # ---- Fake client with models.generate_content -----------------------
    class _FakeGoogleCandidate:
        def __init__(self, content=None):
            self.content = content

    class _FakeGoogleResponse:
        """Mimics GenerateContentResponse. Tests set _responses on the
        fake models object to queue canned responses."""
        def __init__(self, text="", function_calls=None, usage=None):
            parts = []
            if text:
                parts.append(_FakePart(text=text))
            for fc in (function_calls or []):
                parts.append(_FakePart(function_call=fc))
            self.candidates = [_FakeGoogleCandidate(
                content=_FakeContent(role="model", parts=parts)
            )]
            u = usage or {}
            self.usage_metadata = types.SimpleNamespace(
                prompt_token_count=u.get("input_tokens", 0),
                candidates_token_count=u.get("output_tokens", 0),
            )

    class _FakeGoogleModels:
        def __init__(self):
            self._responses = []

        def set_responses(self, responses):
            self._responses = list(responses)

        def generate_content(self, *, model, contents, config=None):
            if self._responses:
                return self._responses.pop(0)
            return _FakeGoogleResponse(text="")

    class _Client:
        def __init__(self, **kwargs):
            self.models = _FakeGoogleModels()

    genai_mod.Client = _Client
    genai_mod.types = types_mod
    # core/client.py does `from google import genai`, so `google.genai`
    # must be an attribute on the `google` module as well as a key in
    # sys.modules.
    google_mod.genai = genai_mod
    return google_mod, genai_mod


# ---------------------------------------------------------------------------
# ---- Fake sqlmodel -------------------------------------------------------
# ---------------------------------------------------------------------------

def _build_fake_sqlmodel_module():
    """Minimal fake that supports storage.py, database.py, and
    core/reasoning/pipeline_storage.py IMPORT-TIME needs (which happen
    when core.client -> core.loop -> core.memory -> storage -> database
    or orchestrator -> pipeline_storage is imported).

    Beyond import-time, supports enough of construction + basic CRUD
    (add / commit / refresh / get) for orchestrator tests to exercise
    create_pipeline_run / update_pipeline_run WITHOUT monkeypatching
    them out. Per-test fixtures for real persistence (test_memory_write_through,
    test_pipeline_storage) swap these out for real sqlmodel against a
    tmp_path DB before the test body runs.

    The fake Session maintains an in-memory store keyed by (model, pk)
    so get() after add()+commit() returns the same object, and refresh()
    populates any Field-default_factory attributes (UUIDs, datetimes)
    that were left None at add() time.
    """
    mod = types.ModuleType("sqlmodel")

    # Track declared classes so the Session fake can introspect defaults
    # and store/retrieve them across commit/refresh. Keyed by identity.
    _registered_models: dict = {}

    def _Field(default=None, default_factory=None, sa_type=None, **kwargs):
        # Returns a sentinel describing the field's default behavior.
        # The _SQLModel.__init_subclass__ collects these so __init__ can
        # apply defaults at construction time, simulating pydantic's
        # behavior on real SQLModel classes.
        return {"default": default, "default_factory": default_factory}

    class _SQLModel:
        @classmethod
        def __init_subclass__(cls, table=False, **kwargs):
            super().__init_subclass__(**kwargs)
            _registered_models[cls] = {
                "table": table,
                "fields": dict(cls.__dict__),  # snapshot Field(...) sentinels
            }
            # Build a per-class __init__ that accepts every Field in the
            # class body as a kwarg, applying the Field's default /
            # default_factory when the kwarg isn't passed.
            field_defaults = {}
            for name, attr in cls.__dict__.items():
                if isinstance(attr, dict) and "default" in attr and "default_factory" in attr:
                    if attr["default"] is not None:
                        field_defaults[name] = attr["default"]
                    elif attr["default_factory"] is not None:
                        # Sentinel: __init__ will call the factory if missing.
                        field_defaults[name] = ("__factory__", attr["default_factory"])
                    else:
                        field_defaults[name] = None  # explicit None default
                elif name in ("id", "thread_id") and name not in field_defaults:
                    # Plain annotation without Field(...) -- pydantic would
                    # make it required; we leave it None to mirror real
                    # SQLModel's default-factory behavior for primary keys.
                    field_defaults[name] = None

            def _make_init(defaults):
                def __init__(self, **data):
                    for name, default in defaults.items():
                        if name in data:
                            setattr(self, name, data[name])
                        elif isinstance(default, tuple) and default[0] == "__factory__":
                            setattr(self, name, default[1]())
                        else:
                            setattr(self, name, default)
                    # Accept any extra kwargs the caller passed (don't raise)
                    # to stay permissive vs pydantic's strict validation.
                    for name, value in data.items():
                        if name not in defaults:
                            setattr(self, name, value)
                return __init__

            cls.__init__ = _make_init(field_defaults)

    def _create_engine(url, **kwargs):
        return types.SimpleNamespace(execute=lambda *a, **k: None)

    # In-memory store shared across all Session instances opened against
    # the same engine: table_name -> {pk: row}. Used by get() to return
    # previously-committed rows; refresh() leaves attributes unchanged
    # under the fake (which is enough for UUID/datetime default-factory
    # values that were already set at __init__ time).
    _store: dict = {}

    def _table_name_for(model):
        return getattr(model, "__name__", str(model))

    class _Session:
        def __init__(self, engine):
            self._pending = []  # rows added but not yet committed

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def add(self, obj):
            self._pending.append(obj)

        def commit(self):
            for obj in self._pending:
                table = _table_name_for(type(obj))
                pk = getattr(obj, "id", None)
                if pk is not None:
                    _store.setdefault(table, {})[pk] = obj
            self._pending = []

        def refresh(self, obj):
            # Real SQLModel refresh() reloads attributes from the DB.
            # Under the fake, default-factory values are already set at
            # __init__ time, so nothing needs refreshing here.
            pass

        def get(self, model, pk):
            return _store.get(_table_name_for(model), {}).get(pk)

        def exec(self, statement):
            return types.SimpleNamespace(all=lambda: list(_store.get("", {}).values()))

    def _select(*args):
        def where(*pred):
            def order_by(*order):
                return types.SimpleNamespace()
            return types.SimpleNamespace(order_by=order_by)
        return types.SimpleNamespace(where=where)

    _JSON = object

    mod.Field = _Field
    mod.SQLModel = _SQLModel
    mod.create_engine = _create_engine
    mod.Session = _Session
    mod.select = _select
    mod.JSON = _JSON
    # metadata.create_all is called by database.py at create_db_and_tables
    _SQLModel.metadata = types.SimpleNamespace(create_all=lambda engine: None)
    return mod


# ---------------------------------------------------------------------------
# ---- Fake httpx ----------------------------------------------------------
# ---------------------------------------------------------------------------

def _build_fake_httpx_module():
    """The offline stand-in for httpx.

    EXTENDED FOR ISSUE #120. It used to be `get(url, **kwargs) -> _Response(
    text="")` and nothing else: no `.url`, no `.history`, no `.headers`, no
    way to queue a response. That is a second-order reason `fetch_url` had no
    tests at all -- **a redirect could not be represented in it**, so #53
    (the blocklist is checked pre-flight only, and the tool reports the URL
    it asked for rather than the one that answered) was not merely untested
    but untestable.

    What is added is deliberately only what a redirect needs to be
    expressible plus a way to queue outcomes. `_Response` still defaults to
    exactly what it returned before, so every existing caller is unaffected.

    Tests drive it through `queue_http_responses()` in tests/conftest.py
    rather than reaching in here.
    """
    mod = types.ModuleType("httpx")

    class _HTTPError(Exception):
        pass

    class _Response:
        def __init__(self, text="", status_code=200, url=None, headers=None,
                     history=()):
            self.text = text
            self.status_code = status_code
            # The URL that ANSWERED. Real httpx sets this to the final hop
            # after following redirects, which is the whole distinction #53
            # turns on -- fetch_url reports `parsed.url`, the one it asked
            # for, so a redirected fetch is reported under the requesting
            # domain.
            self.url = url
            self.headers = dict(headers or {})
            # The hops that were followed, oldest first, exactly as real
            # httpx orders them. Empty for a direct answer.
            self.history = list(history)

        def raise_for_status(self):
            # Real httpx raises for 4xx/5xx only -- 3xx is NOT an error, which
            # is one of the four facts behind the arXiv 301 incident and the
            # reason ET.fromstring("") saw an empty body rather than a raise.
            if self.status_code >= 400:
                raise _HTTPError(f"HTTP {self.status_code}")

        # ADDED FOR #53/#54. fetch_url now follows redirects BY HAND, so it
        # reads these two on every response. Both mirror real httpx's rule
        # rather than a rule invented here:
        #
        #   is_redirect   = a 3xx status AND a Location header. A 3xx with
        #                   no Location is not followable, and httpx says so.
        #   next_request  = the hop to issue next. Real httpx populates it
        #                   when follow_redirects=False precisely so a
        #                   caller can follow manually, which is what
        #                   fetch_url does now.
        #
        # Deliberately thin. The tests that actually PIN the per-hop policy
        # check drive REAL httpx through a MockTransport (see
        # test_fetch_url.py) -- a fake written to match the new code cannot
        # be evidence that the new code matches httpx.
        @property
        def is_redirect(self):
            return 300 <= self.status_code < 400 and "location" in {
                k.lower() for k in self.headers}

        @property
        def next_request(self):
            if not self.is_redirect:
                return None
            location = next(v for k, v in self.headers.items()
                            if k.lower() == "location")
            return types.SimpleNamespace(url=location)

    # Queued outcomes, oldest first. An entry is either a _Response or an
    # exception INSTANCE to raise -- both are things a caller must handle,
    # and a fake that can only succeed cannot exercise the error path.
    mod._queued = []
    mod._requests = []          # every (url, kwargs) the code under test sent

    def _get(url, **kwargs):
        mod._requests.append((url, kwargs))
        if not mod._queued:
            # Unchanged default, so this stays a drop-in for every existing
            # caller that never queued anything.
            return _Response(text="", url=url)
        outcome = mod._queued.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        if outcome.url is None:
            outcome.url = url
        return outcome

    def _stream(method, url, **kwargs):
        """ROADMAP_v2 §31 (H7). fetch_url streams now, so the fake has to.

        Same queue and the same recording as _get -- a test that queues a
        response does not have to know which of the two the tool reached
        for. Returns a context manager because that is how httpx.stream
        is used and the `with` block is where the connection is dropped
        early; a fake that returned a bare response would let a caller
        forget it and still pass.

        `iter_bytes` yields in SMALL pieces on purpose. One giant chunk
        would satisfy any cap on the first iteration and make a broken
        bound look like a working one -- the double would be deciding
        the test's outcome instead of the code.
        """
        response = _get(url, method=method, **kwargs)

        class _Streamed:
            def __enter__(inner):
                return response

            def __exit__(inner, *exc):
                return False

        return _Streamed()

    def _iter_bytes(self, chunk_size=1024):
        encoding = getattr(self, "encoding", None) or "utf-8"
        raw = self.text.encode(encoding, "replace")
        for start in range(0, len(raw), chunk_size):
            yield raw[start:start + chunk_size]

    _Response.iter_bytes = _iter_bytes

    class _HTTPTransport:
        """What `_pinned`'s transport is a subclass of. Nothing is sent
        through it here: tests/test_pinned_address.py drives the real one."""

    class _Client:
        """The client `_pinned.stream` opens, answering as `stream` does.
        `mod.stream` is read at the call, so a test that replaces it stands
        in for a pinned request too."""

        def __init__(self, *, transport=None, **kwargs):
            self._kwargs = kwargs

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def stream(self, method, url, **kwargs):
            return mod.stream(method, url, **{**self._kwargs, **kwargs})

    mod.HTTPTransport = _HTTPTransport
    mod.Client = _Client
    mod.HTTPError = _HTTPError
    mod.get = _get
    mod.stream = _stream
    mod.Response = _Response
    return mod


# ---------------------------------------------------------------------------
# ---- Fake ddgs -----------------------------------------------------------
# ---------------------------------------------------------------------------

def _build_fake_ddgs_module():
    mod = types.ModuleType("ddgs")

    class _DDGS:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def text(self, query, **kwargs):
            return []

    mod.DDGS = _DDGS
    return mod


def _build_fake_markitdown_module():
    """markitdown is an OPTIONAL extra since #144 -- its only consumer is
    `file_ops._read_rich`, behind `read`, which is globally denied -- so
    `pip install -r requirements.txt` does not provide it.

    `tests/test_file_ops.py` patches `markitdown.MarkItDown`, and
    `mock.patch` with a string target IMPORTS the module to resolve it. So
    the test needed the package installed for a reason unrelated to what it
    asserts: it replaces `MarkItDown` with a MagicMock and never touches the
    real library. That is exactly the case these fakes exist for, and CI
    found it -- the suite was green on a machine where markitdown happened
    to still be installed.

    `convert` RAISES rather than returning something plausible. Nothing
    should reach it unpatched, and a loud failure naming the stub beats a
    fake conversion that reads as a real one.
    """
    mod = types.ModuleType("markitdown")

    class _MarkItDown:
        def convert(self, *args, **kwargs):
            raise RuntimeError(
                "conftest's offline markitdown stub was called unpatched. "
                "Patch markitdown.MarkItDown, or install the real package "
                "with `pip install -e \".[documents]\"`."
            )

    mod.MarkItDown = _MarkItDown
    return mod


# ---------------------------------------------------------------------------
# ---- Install the fakes ---------------------------------------------------
# ---------------------------------------------------------------------------

_INSTALLED = False


def _install_fake_sdks():
    global _INSTALLED
    if _INSTALLED:
        return
    sys.modules["openai"] = _build_fake_openai_module()
    sys.modules["anthropic"] = _build_fake_anthropic_module()
    google_mod, genai_mod = _build_fake_google_module()
    sys.modules["google"] = google_mod
    sys.modules["google.genai"] = genai_mod
    sys.modules["google.genai.types"] = genai_mod.types
    sys.modules["sqlmodel"] = _build_fake_sqlmodel_module()
    sys.modules["httpx"] = _build_fake_httpx_module()
    sys.modules["ddgs"] = _build_fake_ddgs_module()
    sys.modules["markitdown"] = _build_fake_markitdown_module()
    _INSTALLED = True


_install_fake_sdks()


# ---------------------------------------------------------------------------
# ---- A throwaway home (batch 243) -------------------------------------------
# ---------------------------------------------------------------------------
#
# Measured before it was built, with a plugin that gave each worker an empty
# HOME and listed what landed in it: 33 tests in `test_config_update.py`
# wrote the developer's real `~/.config/venastine/config-state/
# installs.json` (the owner's Windows copy held 809 entries, every one a
# pytest temp path), and one in `test_project_path_guard.py` created their
# `mcp.json`. A per-test HOME change could not have stopped the first:
# `config_update.CONFIG_HOME` is computed when the module is imported, which
# is during collection, before any fixture runs. So the redirect is here.
#
# ONE FOLDER PER PROCESS. Each xdist worker imports this file itself and
# makes its own, so two workers' tests never share a home. It is removed at
# exit. `SUITE_HOME_VARIABLE` names it for the check in `tests/conftest.py`,
# which spells the name again because it cannot import this module.
#
# What is KEPT pointing at the real home, because it is the machine's
# tooling rather than the harness's state: the user site of a `pip install
# --user` (a child Python would otherwise lose the packages the suite runs
# on), Docker's client configuration (the image-build integration test
# needs the daemon's context), and rustup's and cargo's homes where they
# exist. That last is measured: pip puts `rustc --version` in its user
# agent, so every real pip run -- `ensurepip` inside `python -m venv`
# among them -- starts rustup's proxy, which wrote `.rustup/settings.toml`
# into the throwaway home of the real-uv integration tests. GitHub's images
# ship rustup too. The XDG_*_HOME variables are dropped, since each one
# names a folder of the real home.

#: The environment variable holding this process's throwaway home.
SUITE_HOME_VARIABLE = "VENASTINE_SUITE_HOME"


def _throwaway_home() -> str:
    real = os.path.expanduser("~")
    if site.ENABLE_USER_SITE:
        os.environ.setdefault("PYTHONUSERBASE", site.getuserbase())
    os.environ.setdefault("DOCKER_CONFIG", os.path.join(real, ".docker"))
    for name, folder in (("RUSTUP_HOME", ".rustup"), ("CARGO_HOME", ".cargo")):
        if os.path.isdir(os.path.join(real, folder)):
            os.environ.setdefault(name, os.path.join(real, folder))
    for name in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME",
                 "XDG_STATE_HOME"):
        os.environ.pop(name, None)
    home = tempfile.mkdtemp(prefix="venastine-suite-home-")
    atexit.register(shutil.rmtree, home, ignore_errors=True)
    os.environ["HOME"] = home
    os.environ["USERPROFILE"] = home
    os.environ[SUITE_HOME_VARIABLE] = home
    return home


_throwaway_home()


# ---------------------------------------------------------------------------
# ---- One colour depth for every test process (batch 257) -------------------
# ---------------------------------------------------------------------------
#
# The transcript's diff rows read the terminal's colour depth off Textual's
# console (`tui/themes.colour_depth`), and Rich decides that depth from the
# process environment. Measured: a pilot app reports '256' on the owner's
# Windows box, and Rich answers 'standard' on Linux with no TERM or with
# TERM=xterm. So one test would draw a blended band on one machine, a cube
# band on a second and coloured text on a third. TEXTUAL_COLOR_SYSTEM is
# Textual's own override, read once when `textual.constants` is imported,
# so it is set here, before any test module imports Textual. A test about
# another depth sets the console's depth itself.
os.environ["TEXTUAL_COLOR_SYSTEM"] = "truecolor"


# ---------------------------------------------------------------------------
# ---- Running the suite in parallel (batch 109) ----------------------------
# ---------------------------------------------------------------------------
#
# WHY THIS IS IN THE *ROOT* CONFTEST AND NOT tests/conftest.py. Both are
# loaded before collection, but only this one is loaded before
# `pytest_cmdline_main`, and that is where xdist resolves `-n auto` into a
# number. pytest reads `<rootdir>/conftest.py` as an INITIAL conftest; a
# `pytest_xdist_auto_num_workers` in any other file is simply never called,
# silently, and `-n auto` would go back to meaning every core.

#: What `-n auto` spends. NOT a tuning constant to raise -- the whole point
#: is that a contributor can run the suite and keep using the machine, and
#: most of them are on the laptop they are also reading code on. Someone who
#: wants the rest of the box says so with `-n logical`.
_CPU_SHARE = 0.7


def _usable_cpus() -> int:
    """The cores this process may actually run on.

    `os.cpu_count()` reports the MACHINE, not the allowance: a cgroup quota
    or a CPU affinity mask makes it an overcount, and CI is exactly where
    both live. Prefer the narrower answers where the interpreter has them,
    and fall back only when it does not.
    """
    counter = getattr(os, "process_cpu_count", None)      # 3.13+
    if counter is not None:
        count = counter()
        if count:
            return count
    if hasattr(os, "sched_getaffinity"):                  # POSIX
        return len(os.sched_getaffinity(0)) or 1
    return os.cpu_count() or 1


try:
    import xdist  # noqa: F401
except ImportError:                                       # pragma: no cover
    # NOT DECORATION. pluggy's `check_pending()` rejects a hook
    # implementation whose spec no loaded plugin registered, so defining
    # the function below unconditionally would turn `pytest -p no:xdist`
    # into a PluginValidationError instead of a plain missing-plugin
    # message -- a confusing failure on the one invocation someone reaches
    # for when they suspect xdist.
    pass
else:
    def pytest_xdist_auto_num_workers(config):
        """`-n auto` is 70% of the cores, rounded, never fewer than one.

        xdist publishes this hook for exactly this purpose, which is why
        nothing here mutates `config.option` or depends on hook ordering
        against xdist's own `pytest_cmdline_main`.

        Rounded half-up, so the table is statable: 2 cores -> 1 worker,
        4 -> 3, 6 -> 4, 8 -> 6, 10 -> 7, 12 -> 8, 16 -> 11.

        `-n logical` RETURNS None ON PURPOSE, deferring to xdist's own
        detector so that spelling keeps meaning "every core". That leaves
        four dials, all in xdist's own vocabulary and none invented here:

            -n auto      70% of what this process may use  (the default,
                         and what CI runs -- see pytest.ini)
            -n logical   all of them; measured NOT faster, twice
            -n <N>       exactly N
            -n0          serial -- the escape hatch for a debugger, for
                         the mutation harness, and for anything that reads
                         pytest's output

        THAT ANNOTATION USED TO SAY CI RAN `-n logical`, AND IT DOES NOT
        (batch 151). It runs `python -m pytest -q` in both
        workflows, under a comment in `tests.yml` that carries three runs
        of paired measurements and concludes "So CI runs exactly what a
        contributor runs". So the one file that owns this decision was the
        one file describing CI as taking the other branch, in the line a
        reader opens to find out what the dials mean -- and `AGENTS.md`
        names that conclusion as something not to re-derive from the
        measurements, which is precisely what a reader would do from here.
        The invocation is stated in `pytest.ini` and in the workflows; this
        table points at them rather than becoming a fourth copy.
        """
        if config.option.numprocesses != "auto":
            return None
        usable = _usable_cpus()
        return max(1, min(usable, int(usable * _CPU_SHARE + 0.5)))
