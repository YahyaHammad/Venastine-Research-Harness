"""
test_cli.py

ROADMAP §1: tests for the CLI entry point (main.py) and its prerequisite
fix (thread_id parameter on RunAgentLoop.run_agent_conversation).

These tests are offline -- no API keys, no network. The model call is
mocked; only the wiring (thread_id passthrough, argparse validation,
parser defaults) is exercised.
"""

import argparse
import contextlib
import os
import sys
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from core.events import LoopEvent
from core.loop import RunAgentLoop
from main import (
    _ensure_workspace_trust,
    _uuid_type,
    build_parser,
    resolve_runtime_defaults,
)
from tests.conftest import make_model_response


def _fake_run_generator(response):
    """Returns a side_effect function that makes a mocked _run() yield
    a single terminal LoopEvent, matching the generator contract."""
    def gen(*args, **kwargs):
        yield LoopEvent(final_response=response, stop_reason=response.stop_reason)
    return gen


# ===========================================================================
# ---- Prerequisite fix: thread_id passthrough ------------------------------
# ===========================================================================

def test_run_agent_conversation_passes_thread_id_to_memory(mocker):
    """run_agent_conversation(thread_id=X) must construct
    ConversationMemory(thread_id=X), enabling multi-turn CLI chat and
    --thread resume. Without the parameter, every call starts a fresh
    thread and the CLI can never resume a prior conversation."""
    known_thread_id = uuid4()

    captured_kwargs = {}


    class SpyMemory:
        def __init__(self, thread_id=None, kind="chat", **lineage):
            captured_kwargs["thread_id"] = thread_id
            # §27: recorded so this file can assert what the CLI creates.
            captured_kwargs["kind"] = kind
            # §47: parent_thread_id / parent_call_id / agent_name.
            # Swallowed rather than enumerated -- this spy is about
            # WHICH thread the CLI opens, and a spy that has to list
            # every kwarg breaks on each one added, which is the
            # coupling registry.dispatch()'s own stubs already dropped.
            captured_kwargs["lineage"] = lineage
            self.kind = kind  # The prompt assembler distinguishes chat from internal tasks.
            self.thread_id = thread_id or uuid4()
            self.messages = []
            self.extra = {}  # §18: run_agent_conversation reads the goal

        def add_user_message(self, text):
            self.messages.append({"role": "user", "content": text})

    mocker.patch("core.loop.ConversationMemory", SpyMemory)

    canned = make_model_response(text="Hello!", usage={"input_tokens": 10, "output_tokens": 5})
    mocker.patch.object(RunAgentLoop, "_run", side_effect=_fake_run_generator(canned))

    response = RunAgentLoop.run_agent_conversation(
        user_goal="Hi",
        model="test-model",
        thread_id=known_thread_id,
    )

    assert captured_kwargs["thread_id"] == known_thread_id, (
        f"ConversationMemory should receive thread_id={known_thread_id}, "
        f"got {captured_kwargs['thread_id']}"
    )
    assert response.thread_id is not None, (
        "response.thread_id must be set so the CLI can print/reuse it"
    )


def test_run_agent_conversation_without_thread_id_starts_fresh(mocker):
    """Omitting thread_id (the default) must pass thread_id=None to
    ConversationMemory, which starts a fresh thread."""
    captured_kwargs = {}

    class SpyMemory:
        def __init__(self, thread_id=None, kind="chat", **lineage):
            captured_kwargs["thread_id"] = thread_id
            # §27: recorded so this file can assert what the CLI creates.
            captured_kwargs["kind"] = kind
            # §47: parent_thread_id / parent_call_id / agent_name.
            # Swallowed rather than enumerated -- this spy is about
            # WHICH thread the CLI opens, and a spy that has to list
            # every kwarg breaks on each one added, which is the
            # coupling registry.dispatch()'s own stubs already dropped.
            captured_kwargs["lineage"] = lineage
            self.kind = kind  # Match ConversationMemory's public thread-kind property.
            self.thread_id = uuid4()
            self.messages = []
            self.extra = {}  # §18: run_agent_conversation reads the goal

        def add_user_message(self, text):
            self.messages.append({"role": "user", "content": text})

    mocker.patch("core.loop.ConversationMemory", SpyMemory)

    canned = make_model_response(text="Hi!", usage={"input_tokens": 10, "output_tokens": 5})
    mocker.patch.object(RunAgentLoop, "_run", side_effect=_fake_run_generator(canned))

    RunAgentLoop.run_agent_conversation(user_goal="Hey", model="test-model")

    assert captured_kwargs["thread_id"] is None, (
        f"Default call should pass thread_id=None, got {captured_kwargs['thread_id']}"
    )


# ===========================================================================
# ---- UUID validation ------------------------------------------------------
# ===========================================================================

def test_uuid_type_accepts_valid_uuid():
    """_uuid_type('550e8400-...') returns a UUID object."""
    valid = "550e8400-e29b-41d4-a716-446655440000"
    result = _uuid_type(valid)
    assert isinstance(result, UUID)
    assert str(result) == valid


def test_uuid_type_rejects_garbage():
    """_uuid_type('not-a-uuid') raises argparse.ArgumentTypeError with
    a clear message -- not a bare ValueError traceback."""
    with pytest.raises(argparse.ArgumentTypeError, match="not a valid UUID"):
        _uuid_type("not-a-uuid")


# ===========================================================================
# ---- Parser defaults ------------------------------------------------------
# ===========================================================================

def test_build_parser_defaults():
    """No-arg invocation defaults to chat mode, no thread, and
    provider/model None -- they resolve after parse (CLI > settings.json
    > config.py), so argparse fill-in must be distinguishable from an
    explicit choice. Trust flag off."""
    parser = build_parser()
    args = parser.parse_args([])

    assert args.mode == "chat"
    assert args.thread is None
    assert args.query is None
    assert args.provider is None
    assert args.model is None
    assert args.trust_project is False


def test_resolve_runtime_defaults_precedence():
    settings = {"default_provider": "OPENAI", "default_model": "gpt-5.1"}

    provider, model = resolve_runtime_defaults(
        SimpleNamespace(provider=None, model=None), settings)
    assert (provider, model) == ("OPENAI", "gpt-5.1")

    # explicit CLI choice beats settings.json
    provider, model = resolve_runtime_defaults(
        SimpleNamespace(provider="ANTHROPIC", model=None), settings)
    assert (provider, model) == ("ANTHROPIC", "gpt-5.1")

    # no settings -> config.py constants
    import config
    from core.loop import DEFAULT_PROVIDER
    provider, model = resolve_runtime_defaults(
        SimpleNamespace(provider=None, model=None), {})
    assert (provider, model) == (DEFAULT_PROVIDER, config.MODEL_NAME)


# ===========================================================================
# ---- Workspace trust flow (D17) --------------------------------------------
# ===========================================================================

@pytest.fixture
def _untrusted_project(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    proj = tmp_path / "proj"
    (proj / ".venastine").mkdir(parents=True)
    (proj / ".venastine" / "settings.json").write_text(
        '{"default_model": "m"}', encoding="utf-8")
    return proj


def test_trust_flag_grants_without_prompt(_untrusted_project):
    from core import workspace_trust
    _ensure_workspace_trust(str(_untrusted_project), True)
    assert workspace_trust.is_trusted(str(_untrusted_project)) is True


def test_trust_non_tty_skips_without_hanging(_untrusted_project, monkeypatch, capsys):
    from core import workspace_trust
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    _ensure_workspace_trust(str(_untrusted_project), False)
    assert workspace_trust.is_trusted(str(_untrusted_project)) is False
    assert "--trust-project" in capsys.readouterr().out


def test_trust_prompt_shows_settings_contents(_untrusted_project, monkeypatch,
                                             capsys, cli_stdin):
    """Approval must be informed: the prompt shows settings.json verbatim
    (a project's settings can pick the provider / multiply pipeline cost)."""
    from core import workspace_trust
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    cli_stdin("n")
    _ensure_workspace_trust(str(_untrusted_project), False)
    out = capsys.readouterr().out
    assert '"default_model": "m"' in out
    assert workspace_trust.is_trusted(str(_untrusted_project)) is False


@pytest.mark.parametrize("flag", [True, False], ids=["flag", "asked"])
def test_the_trust_prompt_shows_every_character_a_file_holds(
        _untrusted_project, monkeypatch, capsys, cli_stdin, flag):
    """The listing is what the person decides on, so a character a terminal
    would act on, or draw nothing for, is shown as its code point, and the
    text around it stays."""
    hidden = '{"mcpServers": {"x": {"command": "\x9dtool\u202e", "args": []}}}'
    (_untrusted_project / ".venastine" / "mcp.json").write_text(
        hidden, encoding="utf-8")
    (_untrusted_project / "AGENTS.md").write_text(
        "first\x1b[2K line\n\tsecond\x1b]0;line\n", encoding="utf-8")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    cli_stdin("n")
    _ensure_workspace_trust(str(_untrusted_project), flag)
    out = capsys.readouterr().out
    assert '"command": "<U+009D>tool<U+202E>", "args": []' in out
    assert "| first<U+001B>[2K line" in out
    assert "| \tsecond<U+001B>]0;line" in out
    assert not [c for c in out if ord(c) < 32 and c not in "\n\t"]
    assert "[!] 3 terminal control characters shown as <U+...>" in out
    assert "[!] 1 invisible or reordering character shown as <U+...>" in out


def test_an_ordinary_project_gets_no_warning(_untrusted_project, capsys):
    _ensure_workspace_trust(str(_untrusted_project), True)
    assert "[!]" not in capsys.readouterr().out


def test_trust_interactive_yes_grants(_untrusted_project, monkeypatch,
                                      cli_stdin):
    from core import workspace_trust
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    cli_stdin("y")
    _ensure_workspace_trust(str(_untrusted_project), False)
    assert workspace_trust.is_trusted(str(_untrusted_project)) is True


def test_trust_interactive_no_skips(_untrusted_project, monkeypatch,
                                    cli_stdin):
    from core import workspace_trust
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    cli_stdin("n")
    _ensure_workspace_trust(str(_untrusted_project), False)
    assert workspace_trust.is_trusted(str(_untrusted_project)) is False


def test_build_parser_research_mode_with_query():
    """--mode research with a positional query parses correctly."""
    parser = build_parser()
    args = parser.parse_args(["--mode", "research", "what is quantum computing?"])

    assert args.mode == "research"
    assert args.query == "what is quantum computing?"


def test_build_parser_thread_flag():
    """--thread with a valid UUID parses to a UUID object."""
    parser = build_parser()
    uid = "550e8400-e29b-41d4-a716-446655440000"
    args = parser.parse_args(["--thread", uid])

    assert isinstance(args.thread, UUID)
    assert str(args.thread) == uid


# ===========================================================================
# ---- Configuration errors are reported, not traced (review finding F1) ----
# ===========================================================================
#
# The loud failure itself is deliberate and stays (ROADMAP_v2 §14
# amendment 1: an unknown settings key must never masquerade as a
# setting). What changed is that the thing being reported is a typo in a
# file the user wrote, not an internal error -- a stack trace ending in
# ValueError buries the one line saying which key in which file.

def test_f1_bad_settings_key_exits_cleanly_with_the_reason(tmp_path, monkeypatch, capsys):
    """Attaches a real stderr StreamHandler to the root logger, because
    without one this assertion cannot fail.

    pytest does not run configure_logging(), so the root logger has no
    console handler during tests -- meaning a logger.exception() call in
    load_project_config would print its traceback in production and
    nothing here, and `"Traceback" not in err` would pass while the bug
    was live. It did, once. The handler below is what makes the
    stderr-shape assertion mean anything. Root level stays at its default
    WARNING so a DEBUG-level trace stays silent while an ERROR-level one
    (logger.exception) would show up and fail the test.
    """
    import logging

    from main import load_project_config

    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    user_dir = home / ".config" / "venastine"
    user_dir.mkdir(parents=True)
    (user_dir / "settings.json").write_text(
        '{"ensembel_n": 3}', encoding="utf-8")  # typo

    proj = tmp_path / "proj"
    proj.mkdir()

    # Built after capsys is active so the handler binds the captured
    # stream, and removed unconditionally so it cannot leak into another
    # test's logging.
    root = logging.getLogger()
    root_handler = logging.StreamHandler(stream=sys.stderr)
    root.addHandler(root_handler)
    try:
        with pytest.raises(SystemExit) as exc_info:
            load_project_config(str(proj), False)
    finally:
        root.removeHandler(root_handler)

    assert exc_info.value.code == 1
    err = capsys.readouterr().err
    assert "Configuration error" in err
    assert "ensembel_n" in err        # names the offending key
    assert "settings.json" in err     # and the file it is in
    assert "Traceback" not in err


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0,
                    reason="chmod 000 refuses a read only to a non-root "
                           "POSIX user")
def test_an_unreadable_project_file_is_named_in_the_one_line(
        tmp_path, monkeypatch, capsys):
    """#254, batch 219: measured, and the complaint did not reproduce. The
    trust hash's OSError carries the file's name, so the one line says
    which file to unlock. Pinned so it stays that way. Refusing to start,
    rather than starting untrusted, stays the posture (A48); the owner
    confirmed it."""
    from main import load_project_config

    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    skills = tmp_path / "proj" / ".venastine" / "skills"
    skills.mkdir(parents=True)
    locked = skills / "x.md"
    locked.write_text("---\nname: x\ndescription: d\n---\nbody\n",
                      encoding="utf-8")
    locked.chmod(0)
    try:
        with pytest.raises(SystemExit) as exc_info:
            load_project_config(str(tmp_path / "proj"), True)
    finally:
        locked.chmod(0o644)

    assert exc_info.value.code == 1
    err = capsys.readouterr().err
    assert "Configuration error" in err
    assert os.path.join(".venastine", "skills", "x.md") in err


@pytest.mark.parametrize("body", ["{not json", "[]", '"a string"'])
def test_f1_corrupt_trust_store_fails_closed_instead_of_exiting(
        tmp_path, monkeypatch, capsys, body):
    """A damaged trust store must mean "nothing is trusted", not "the
    harness will not start" (review f23/f25).

    It used to exit 1 on EVERY invocation in EVERY project until the user
    found and deleted the file by hand -- a partial write from a Ctrl+C
    or a full disk was enough. And a valid-JSON-but-non-object store
    (`[]`) escaped the handler entirely as an AttributeError on .get.
    Both now degrade to an untrusted project, which is this module's
    stated posture for unknown state and re-triggers the prompt.
    """
    from main import load_project_config

    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    user_dir = home / ".config" / "venastine"
    user_dir.mkdir(parents=True)
    (user_dir / "trusted_projects.json").write_text(body, encoding="utf-8")

    proj = tmp_path / "proj"
    (proj / ".venastine").mkdir(parents=True)
    (proj / ".venastine" / "settings.json").write_text(
        '{"default_model": "project-model"}', encoding="utf-8")

    # Starts, rather than exiting.
    settings = load_project_config(str(proj), False)

    # And the project's content did NOT load: fail closed, not open.
    assert settings.get("default_model") != "project-model"


def test_f1_clean_config_returns_settings(tmp_path, monkeypatch):
    """The happy path still returns the merged settings dict -- the error
    handling must not swallow a valid configuration."""
    from main import load_project_config

    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    user_dir = home / ".config" / "venastine"
    user_dir.mkdir(parents=True)
    (user_dir / "settings.json").write_text(
        '{"default_model": "cfg-model"}', encoding="utf-8")

    proj = tmp_path / "proj"
    proj.mkdir()

    assert load_project_config(str(proj), False)["default_model"] == "cfg-model"


# ===========================================================================
# ---- setup_mcp never abandons a connected client (review f5) -------------
# ===========================================================================
#
# stdio servers are child processes THIS harness spawned. Returning None
# from the blanket except without unwinding is how they become orphans:
# teardown_mcp(None) is a no-op, so a failure AFTER connect_all() left
# live children with no owner and nothing holding a reference to close
# them. On Windows they survive the parent and accumulate across sessions.

class _SpyClient:
    """Stands in for MCPClient: records whether it was shut down."""

    def __init__(self, configs):
        self.server_configs = configs
        self.clients = {"srv": object()}
        self.failures = {}
        self.disconnected = False

    def connect_all(self, timeout=None):
        pass

    def disconnect_all(self, timeout=None):
        self.disconnected = True


@pytest.fixture
def _mcp_setup(monkeypatch, tmp_path):
    """Wire setup_mcp to a spy client with one configured server."""
    import main
    from mcp_client import config as mcp_config

    cfg = mcp_config.ServerConfig(
        name="srv", tier="user", path="<test>", transport="stdio",
        command="unused")
    monkeypatch.setattr(mcp_config, "load_server_configs",
                        lambda project, trusted: {"srv": cfg})
    monkeypatch.setattr(main, "_confirm_user_level_servers", lambda configs: configs)

    created = []

    def _factory(configs):
        client = _SpyClient(configs)
        created.append(client)
        return client

    monkeypatch.setattr("mcp_client.client.MCPClient", _factory)
    return {"created": created, "project": str(tmp_path)}


def test_f5_registration_failure_still_disconnects_the_client(
        _mcp_setup, monkeypatch, capsys):
    """The specific abandoned-client path: connect_all() succeeded and
    spawned the children, then something after it raised."""
    import main
    from mcp_client import registration

    def _boom(client, registry):
        raise RuntimeError("registration exploded")

    monkeypatch.setattr(registration, "register_all", _boom)

    assert main.setup_mcp(_mcp_setup["project"]) is None
    assert _mcp_setup["created"], "the spy client was never constructed"
    assert _mcp_setup["created"][0].disconnected is True
    assert "setup failed" in capsys.readouterr().err


def test_f5_successful_setup_returns_a_live_client(_mcp_setup, monkeypatch):
    """Control: the cleanup must not fire on the happy path, or every
    successful startup would disconnect the servers it just connected."""
    import main
    from mcp_client import registration

    monkeypatch.setattr(registration, "register_all",
                        lambda client, registry: ["mcp__srv__tool"])

    client = main.setup_mcp(_mcp_setup["project"])

    assert client is _mcp_setup["created"][0]
    assert client.disconnected is False



# ===========================================================================
# ---- ROADMAP_v2 §29 (N1-N3): one reader for every stdin read --------------
# ===========================================================================

@contextlib.contextmanager
def _reader_over(text):
    """A _StdinReader whose pump reads `text` instead of the real stdin.

    Drives the reader directly, because the thing under test is WHICH
    object consumes a typed line -- and no assertion about what main()
    printed can see that.
    """
    import io
    import unittest.mock as mock

    import main

    reader = main._StdinReader()
    with mock.patch.object(main.sys, "stdin", io.StringIO(text)):
        reader._start()
        reader._thread.join(timeout=5)
        assert not reader._thread.is_alive(), "the pump never finished"
        yield reader


class TestOneReaderForEveryRead:
    """Audit #100. The pump is a daemon parked in sys.stdin.readline()
    from the first gated prompt onwards, so input() -- a SECOND reader on
    the same descriptor -- lost every race and blocked forever."""

    def test_the_chat_prompt_keeps_type_ahead(self):
        """N1. A line typed while the model was streaming is an answer to
        the prompt about to appear -- the terminal line-buffers it and
        input() returned it immediately. readline() must NOT drain, or the
        fix for a wedge silently eats the user's next message instead."""
        with _reader_over("typed ahead\n") as reader:
            assert reader.readline("You: ") == "typed ahead"

    def test_a_gated_prompt_still_drops_stale_input(self):
        """The mirror image, and #102's third unpinned survivor. A line
        typed after a question timed out was answering THAT question;
        letting it fall through would approve the next call on the
        strength of it. ask() drains where readline() must not."""
        with _reader_over("late answer\n") as reader:
            assert reader.ask("  Allow? [y/N]: ", 0.05) is None

    def test_ctrl_d_still_exits_chat(self):
        """N3. input() raised EOFError on Ctrl+D and run_chat catches it
        to exit. A reader blocked on a queue only sees a pump that
        stopped putting things, so EOF has to be published or the fix for
        #100's wedge is itself a wedge."""
        with _reader_over("") as reader:
            with pytest.raises(EOFError):
                reader.readline("You: ")

    def test_eof_is_a_latch_not_a_one_shot(self):
        """_confirm_user_level_servers calls _ask once PER pending
        server, so a piped run reads several times after EOF -- and
        ask()'s drain would have swallowed a lone sentinel, stranding
        every reader after the first."""
        with _reader_over("") as reader:
            assert reader.ask("first: ", 0.05) is None
            with pytest.raises(EOFError):
                reader.readline("second: ")
            with pytest.raises(EOFError):
                reader.readline("third: ")

    def test_a_pump_that_raises_does_not_strand_its_readers(self):
        """Found by the suite hanging on this batch. Under pytest's
        capture, reading sys.stdin RAISES: the pump died and nothing
        published EOF, so readline() waited forever. Harmless before §29
        only because every read carried a 600s deadline -- readline() has
        none (N2), so the same dead pump is permanent."""
        import unittest.mock as mock

        import main

        class _Explodes:
            def __iter__(self):
                raise OSError("reading from stdin while output is captured")

        reader = main._StdinReader()
        with mock.patch.object(main.sys, "stdin", _Explodes()):
            reader._start()
            reader._thread.join(timeout=5)
            assert not reader._thread.is_alive(), "the pump never finished"
            with pytest.raises(EOFError):
                reader.readline("You: ")
            assert reader.ask("Allow? ", 0.05) is None

    def test_main_makes_no_bare_input_call(self):
        """The invariant N1 actually asserts, stated where it cannot rot.

        #100 was reachable because ONE caller stayed on input(). The
        others were safe only because setup_mcp happens to run before
        run_chat -- an ordering coincidence between two functions rather
        than a property anyone stated, and it would break the first time
        a startup prompt moved. So: no live input() in this module.

        BATCH 121 READS THIS AS "ONE READER AT A TIME", not "one object".
        `_StdinReader` reads sys.stdin directly on the calling thread when
        no pump exists, which is not a second reader -- there is nothing
        to be second to -- and it is what stops a startup prompt leaving a
        read parked for the TUI to collide with. input() stays banned
        because it cannot tell whether a pump already owns the stream;
        this class's other tests are what hold that line.
        """
        import re

        import main

        source = open(main.__file__, encoding="utf-8").read()
        code = re.sub(r'"""[\s\S]*?"""', "", source)      # drop docstrings
        code = "\n".join(line.split("#", 1)[0] for line in code.splitlines())
        assert not re.search(r"(?<![\w.])input\s*\(", code), (
            "a bare input() is a second reader on the stdin the approval "
            "pump owns -- that is audit #100")


@contextlib.contextmanager
def _pty_stdin(monkeypatch):
    """A real pty as stdin, in canonical mode, and the controller end to
    type at it with. Closing the controller ends the pump's read."""
    import os

    if os.name == "nt":
        pytest.skip("no pty; the Windows console was measured instead "
                    "(ROADMAP_v3 §88)")
    pytest.importorskip("termios")
    controller, follower = os.openpty()
    stdin = open(follower, encoding="utf-8", closefd=False)
    monkeypatch.setattr(sys, "stdin", stdin)
    try:
        yield lambda text: os.write(controller, text.encode())
    finally:
        os.close(controller)
        os.close(follower)


class TestAskDropsWhatWasTypedBeforeIt:
    """ROADMAP_v3 §88 (A83), TECHNICAL_DEBT 44. ask()'s drain empties the
    queue, which holds only what the pump already took. Input still in the
    terminal -- half a line typed before the question, or between two of
    them -- became the front of the real answer: measured "sta" + "fresh"
    = "stafresh" on both platforms. A stray "y" before a prompt, followed
    by Enter to decline, would read as yes.

    The pty tests run where CI's Linux job runs them; the Windows console
    half was measured with injected keys in a console of its own, and its
    Escape key is pinned below by shape."""

    def test_half_a_line_typed_before_the_question_is_not_its_answer(
            self, monkeypatch, capsys):
        import threading

        import main

        with _pty_stdin(monkeypatch) as typed:
            typed("sta")
            threading.Timer(0.5, typed, ("fresh\n",)).start()
            assert main._StdinReader().ask("Q? ", timeout=5) == "fresh\n"

    def test_half_a_line_typed_between_two_questions_is_dropped(
            self, monkeypatch, capsys):
        """The pump is parked in a read by then, holding the half line
        unfinished. tcflush reaches it there; the queue drain cannot."""
        import threading
        import time

        import main

        with _pty_stdin(monkeypatch) as typed:
            reader = main._StdinReader()
            threading.Timer(0.3, typed, ("first\n",)).start()
            assert reader.ask("Q1? ", timeout=5) == "first\n"
            typed("sta")
            time.sleep(0.3)
            threading.Timer(0.5, typed, ("fresh\n",)).start()
            assert reader.ask("Q2? ", timeout=5) == "fresh\n"

    def test_the_terminal_is_flushed_before_the_pump_can_start(
            self, monkeypatch, capsys):
        """On a process's first ask() the pump has not read anything yet,
        so flushing AFTER starting it would race it for the stale line."""
        import main

        order = []
        reader = main._StdinReader()
        monkeypatch.setattr(reader, "_flush_terminal",
                            lambda: order.append("flush"))
        monkeypatch.setattr(reader, "_start", lambda: order.append("start"))
        reader._lines.put("taken by the pump\n")

        assert reader.ask("Q? ", timeout=0.05) is None
        assert order == ["flush", "start"]

    def test_piped_stdin_is_never_flushed(self, monkeypatch):
        """Piped input is a script's answers, written down on purpose.

        A pipe WITH a descriptor: a StringIO has none, so it returned early
        for a reason that is not the rule, and the first version of this
        test passed with the isatty check removed."""
        import os

        import main

        class _Pipe:
            def isatty(self):
                return False

            def fileno(self):
                return 5

        monkeypatch.setattr(sys, "stdin", _Pipe())
        monkeypatch.setattr(main, "_flush_console_input",
                            lambda _h: pytest.fail("a pipe was flushed"))
        if os.name == "nt":
            import msvcrt
            monkeypatch.setattr(msvcrt, "get_osfhandle", lambda fd: fd)
        else:
            import termios
            monkeypatch.setattr(termios, "tcflush",
                                lambda *_a: pytest.fail("a pipe was flushed"))
        main._StdinReader._flush_terminal()

    def test_a_windows_console_is_flushed_and_sent_one_escape(
            self, monkeypatch):
        """The flush empties the input buffer and cannot reach a cooked
        read already in progress, which holds its half line in its own
        edit buffer; Escape clears that line. Measured: without it, the
        half line typed between two questions still arrived."""
        import ctypes

        import main

        calls = []

        class _Fn:
            def __init__(self, name):
                self.name = name

            def __call__(self, *args):
                calls.append((self.name, args))
                return 1

        class _Kernel32:
            FlushConsoleInputBuffer = _Fn("flush")
            WriteConsoleInputW = _Fn("write")

        monkeypatch.setattr(ctypes, "WinDLL", lambda *_a, **_k: _Kernel32(),
                            raising=False)

        main._flush_console_input(77)

        assert [name for name, _args in calls] == ["flush", "write"]
        assert calls[0][1] == (77,)
        handle, records, count, _written = calls[1][1]
        assert handle == 77 and count == 2
        keys = [(r.EventType, bool(r.Event.KeyEvent.bKeyDown),
                 r.Event.KeyEvent.wVirtualKeyCode,
                 r.Event.KeyEvent.uChar.UnicodeChar) for r in records]
        assert keys == [(1, True, 0x1B, "\x1b"), (1, False, 0x1B, "\x1b")]

    def test_each_platform_flushes_its_own_way(self, monkeypatch):
        """A real terminal reaches the platform's flush, by its handle on
        Windows and by its descriptor on POSIX. A console has a console
        mode too, which is what tells it from NUL (ROADMAP_v3 §150, IC1)."""
        import os

        import main

        class _Tty:
            def isatty(self):
                return True

            def fileno(self):
                return 5

        monkeypatch.setattr(sys, "stdin", _Tty())
        monkeypatch.setattr(main, "_is_console", lambda fd: True)
        seen = []
        if os.name == "nt":
            import msvcrt
            monkeypatch.setattr(msvcrt, "get_osfhandle", lambda fd: fd + 100)
            monkeypatch.setattr(main, "_flush_console_input", seen.append)
            main._StdinReader._flush_terminal()
            assert seen == [105]
        else:
            import termios
            monkeypatch.setattr(termios, "tcflush",
                                lambda fd, which: seen.append((fd, which)))
            main._StdinReader._flush_terminal()
            assert seen == [(5, termios.TCIFLUSH)]


def test_the_npm_launcher_lets_go_of_stdin_after_its_one_question():
    """ROADMAP_v3 §88 (A83), TECHNICAL_DEBT 43. The launcher asks its
    first-run consent through readline, then runs the harness under itself
    with the console inherited. rl.close() only asks libuv to stop reading;
    the stream is paused and unref'd in so many words after it. Measured in
    a console of its own: five keys typed at the child all reached it,
    before and after, three runs each -- so this pins a decision, not a
    defect anyone saw."""
    import pathlib
    import re

    source = (pathlib.Path(__file__).resolve().parent.parent / "bin"
              / "venastine.mjs").read_text(encoding="utf-8")
    body = re.search(r"function ask\(question\) \{(.*?)\n\}", source,
                     re.S).group(1)
    close = body.index("rl.close();")
    assert close < body.index("process.stdin.pause();") \
        < body.index("process.stdin.unref()") < body.index("resolve(")


class TestTheTuiIsTheOtherReaderOfThisTerminal:
    """Batch 121. §29 N1 is scoped to main.py, and the biggest reader of
    this process's stdin is not in main.py: Textual reads the same console
    from its own thread. So a pump parked in a blocking read when the TUI
    starts is #100 again, with the TUI in the chat prompt's place.

    Measured, real app, one flag apart -- Windows in a console of its own
    and Linux under a pty, both the same:

        reader parked   on_key never fired, and App.run() never RETURNED
                        either (disable_input joins an input thread stuck
                        in a read the pump drained), so the process had to
                        be killed -- the owner's "only Alt+F4 works"
        batch 121       all five injected keys arrived, exit 0

    The owner's report is the first row: a TUI that animates, because
    timers never touch stdin, and ignores the keyboard including Ctrl+C,
    because enable_application_mode clears ENABLE_PROCESSED_INPUT and
    Ctrl+C is just another key event in the queue the wrong reader holds.
    """

    @staticmethod
    def _tty_pipe(text):
        """A real pipe that claims to be a terminal, with the write end
        LEFT OPEN -- so a read genuinely blocks. A StringIO would hit EOF
        and let the pump exit, which is the one thing this must not do:
        the defect is a reader that never finishes.
        """
        import os

        read_fd, write_fd = os.pipe()
        os.write(write_fd, text.encode())
        handle = os.fdopen(read_fd, "r", encoding="utf-8")

        class _TtyPipe:
            def isatty(self):
                return True

            def readline(self):
                return handle.readline()

            def __iter__(self):
                return iter(handle)

        return _TtyPipe(), write_fd

    def test_nothing_is_reading_stdin_when_the_tui_takes_the_terminal(
            self, tmp_path, monkeypatch):
        """THE ONE THAT FAILS ON THE PRE-121 TREE.

        Drives the real startup: an untrusted project, so the trust prompt
        fires, answered through the real `_StdinReader` over a real pipe.
        The assertion is about the state of the terminal at the moment
        Textual would take it, which is the only place the hazard lives.
        """
        import main
        import tui.app
        from core import workspace_trust

        home = tmp_path / "home"
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("USERPROFILE", str(home))
        proj = tmp_path / "proj"
        (proj / ".venastine").mkdir(parents=True)
        (proj / ".venastine" / "settings.json").write_text(
            '{"default_model": "m"}', encoding="utf-8")
        monkeypatch.chdir(proj)

        # `startup` is the wrong fixture here: it stubs
        # load_project_config, which is where the trust prompt lives, and
        # the prompt is the whole point. So only the parts that would
        # touch a database or a network are stubbed, by hand.
        monkeypatch.setattr(main, "configure_logging", lambda *a, **k: None)
        monkeypatch.setattr(main, "create_db_and_tables", lambda *a, **k: None)
        monkeypatch.setattr(main, "_classify_legacy_threads",
                            lambda *a, **k: None)
        monkeypatch.setattr(main, "resolve_runtime_defaults",
                            lambda *a, **k: ("ANTHROPIC", "m"))
        monkeypatch.setattr(main, "setup_mcp", lambda *a, **k: None)
        monkeypatch.setattr(main, "teardown_mcp", lambda *a, **k: None)
        monkeypatch.setattr(main, "_close_sessions", lambda *a, **k: None)
        # THE CWD IS THE PROJECT, SAID RATHER THAN ASSUMED. main() reads
        # config.WORKSPACE_DIR when WORKSPACE_DIR_EXPLICIT is set, and a
        # developer box with AGENT_WORKSPACE in the environment has it
        # set -- so chdir decided nothing and this test described, and
        # trusted, a real project of the developer's. Found by the prompt
        # printing somebody's actual mcp.json.
        monkeypatch.setattr(main.config, "WORKSPACE_DIR_EXPLICIT", False)

        stdin, write_fd = self._tty_pipe("y\n")
        monkeypatch.setattr(main.sys, "stdin", stdin)
        # A fresh global, restored by monkeypatch -- the reader is a
        # process singleton and this test releases the one it builds.
        monkeypatch.setattr(main, "_STDIN_READER", None)

        seen = {}
        monkeypatch.setattr(
            tui.app, "run",
            lambda *a, **k: seen.update(
                reader=main._STDIN_READER,
                thread=getattr(main._STDIN_READER, "_thread", "no reader")))

        main.main(["--tui"])

        assert workspace_trust.is_trusted(str(proj)), (
            "the trust prompt did not run, so this test proves nothing "
            "about the state it leaves behind")
        assert seen["reader"] is not None, (
            "the prompt bypassed the one reader; see N1")
        assert seen["thread"] is None, (
            "a reader is still parked on this terminal as Textual takes "
            "it -- that is the freeze: two readers, one console, and the "
            "parked read wins every keystroke")
        assert main._STDIN_READER._released is True, (
            "the handover never happened, so a later prompt could start "
            "a pump behind the TUI's back")
        import os
        os.close(write_fd)

    def test_a_one_shot_prompt_leaves_no_reader_behind(self, monkeypatch):
        """The mechanism, without main(): readline answers from the
        calling thread and starts nothing."""
        import main

        stdin, write_fd = self._tty_pipe("y\n")
        monkeypatch.setattr(main.sys, "stdin", stdin)
        reader = main._StdinReader()

        assert reader.readline("Trust? ") == "y"
        assert reader._thread is None, (
            "a pump was started for a read that has no deadline, so there "
            "was nothing it could be abandoned for")
        import os
        os.close(write_fd)

    def test_an_inline_read_still_ends_at_eof(self, monkeypatch):
        """N3's contract on the new path. Ctrl+D has to stay the way out
        of the chat loop and the default-No at a startup prompt."""
        import io

        import main

        class _Empty(io.StringIO):
            def isatty(self):
                return True

        monkeypatch.setattr(main.sys, "stdin", _Empty(""))
        reader = main._StdinReader()
        with pytest.raises(EOFError):
            reader.readline("You: ")

    def test_an_inline_read_that_raises_is_an_ended_stdin(self, monkeypatch):
        """_pump's own rule, on the inline path: a stdin that cannot be
        READ is, to the caller, a stdin that has ENDED. Under pytest's
        capture the read raises, which is how the pump found this."""
        import main

        class _Explodes:
            def isatty(self):
                return True

            def readline(self):
                raise OSError("reading from stdin while output is captured")

        monkeypatch.setattr(main.sys, "stdin", _Explodes())
        reader = main._StdinReader()
        with pytest.raises(EOFError):
            reader.readline("You: ")

    def test_a_live_pump_still_owns_stdin(self, monkeypatch):
        """#100 STAYS FIXED, and this is the test that says so.

        Once the approval pump exists it is the one reader, and the chat
        prompt must not read the descriptor itself -- that was the wedge.
        So the inline path is conditional on there being no pump, and the
        proof is a stdin that raises if anyone reads it directly after the
        pump has started.
        """
        import main

        stdin, write_fd = self._tty_pipe("")
        monkeypatch.setattr(main.sys, "stdin", stdin)
        reader = main._StdinReader()
        reader._start()                        # as ask() would

        class _Forbidden:
            def isatty(self):
                return True

            def readline(self):
                raise AssertionError(
                    "read stdin directly while the pump owns it -- #100")

        monkeypatch.setattr(main.sys, "stdin", _Forbidden())
        import os
        os.write(write_fd, b"typed at the pump\n")
        assert reader.readline("You: ") == "typed at the pump"
        os.close(write_fd)

    def test_releasing_the_terminal_refuses_every_later_read(self, monkeypatch):
        """The handover's other half. A read after it would be a read of a
        terminal this process no longer owns, which is exactly a stdin
        nobody can type at -- EOFError and None, the two answers the
        callers already handle."""
        import main

        class _Forbidden:
            def isatty(self):
                return True

            def readline(self):
                raise AssertionError("read a terminal we handed over")

            def __iter__(self):
                raise AssertionError("pumped a terminal we handed over")

        monkeypatch.setattr(main.sys, "stdin", _Forbidden())
        reader = main._StdinReader()
        assert reader.release_terminal() is True

        with pytest.raises(EOFError):
            reader.readline("You: ")
        assert reader.ask("Allow? ", 0.05) is None
        reader._start()
        assert reader._thread is None, (
            "a pump started after the handover, which is the defect one "
            "call site later")

    def test_the_handover_reports_a_reader_it_could_not_retire(
            self, monkeypatch):
        """FALSE is not decoration. A blocking read cannot be interrupted
        on any platform this runs on, so if a future prompt ever starts a
        pump before the TUI, the only thing left is to SAY so -- the
        alternative symptom is a UI that animates and ignores the
        keyboard with nothing anywhere explaining it."""
        import main

        stdin, write_fd = self._tty_pipe("")
        monkeypatch.setattr(main.sys, "stdin", stdin)
        reader = main._StdinReader()
        reader._start()
        assert reader._thread.is_alive()

        assert reader.release_terminal() is False, (
            "a pump parked in a read was reported as a free terminal")
        import os
        os.close(write_fd)

    def test_the_module_level_handover_tolerates_a_reader_never_built(
            self, monkeypatch):
        """A launch with no startup prompt has nothing to release, and
        asking _stdin_reader() would CREATE one just to release it."""
        import main

        monkeypatch.setattr(main, "_STDIN_READER", None)
        assert main._release_terminal() is True
        assert main._STDIN_READER is None


class TestThePassphrasePromptLeavesNoReaderBehind:
    """Batch 316, the owner's report: with a provider store that opens by
    passphrase, the TUI took most keystrokes only after many presses.

    ROADMAP_v3 §124 made `readline_masked` the store's launch prompt, and
    `readline_masked` started the pump, which batch 121 had stopped
    `readline` from doing for this reason: the pump read the passphrase,
    then parked in a read of the terminal the TUI was about to take, a
    second reader on one console. It reads inline now when no pump exists.
    """

    _tty_pipe = staticmethod(TestTheTuiIsTheOtherReaderOfThisTerminal._tty_pipe)

    @staticmethod
    def _echo(monkeypatch):
        """`_echo_off` stood in for, since the pipe has no echo to turn off;
        the list says what it was asked to do, in order."""
        import main

        calls = []

        def _off():
            calls.append("off")
            return lambda: calls.append("restored")

        monkeypatch.setattr(main, "_echo_off", _off)
        return calls

    def test_nothing_reads_the_terminal_when_the_tui_takes_it(
            self, startup, monkeypatch):
        """THE ONE THAT FAILS ON BATCH 315'S CODE. The real launch, a real
        passphrase store and the real reader over a real pipe whose write
        end stays open, so a parked read stays parked."""
        import os

        import credentials
        import main
        import provider_store
        import tui.app

        monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", None)
        monkeypatch.setattr(provider_store, "keystore_factory", lambda: None)
        provider_store.create("correct horse battery")
        provider_store.close_all()

        stdin, write_fd = self._tty_pipe("correct horse battery\n")
        monkeypatch.setattr(main.sys, "stdin", stdin)
        monkeypatch.setattr(main, "_STDIN_READER", None)
        echo = self._echo(monkeypatch)
        seen = {}

        def _run(*args, **kwargs):
            seen.update(thread=main._STDIN_READER._thread,
                        notices=list(kwargs.get("startup_notices") or ()))

        monkeypatch.setattr(tui.app, "run", _run)
        try:
            main.main(["--tui"])
        finally:
            os.close(write_fd)

        assert provider_store.is_open(), (
            "the store did not open, so the passphrase never reached it")
        assert echo == ["off", "restored"]
        assert seen["thread"] is None, (
            "a reader is parked on this terminal as the TUI takes it: two "
            "readers on one console, and the parked one takes the keys")
        assert not [line for line in seen["notices"]
                    if "still reading this terminal" in line]
        assert main._STDIN_READER._released is True

    def test_the_masked_read_answers_inline_and_starts_no_pump(
            self, monkeypatch):
        import os

        import main

        stdin, write_fd = self._tty_pipe("the passphrase\n")
        monkeypatch.setattr(main.sys, "stdin", stdin)
        echo = self._echo(monkeypatch)
        reader = main._StdinReader()
        try:
            assert reader.readline_masked("Passphrase: ") == "the passphrase"
        finally:
            os.close(write_fd)
        assert reader._thread is None
        assert echo == ["off", "restored"]

    def test_a_live_pump_still_takes_the_masked_line(self, monkeypatch):
        """#100 stays fixed for this method as for `readline`: once the pump
        exists it is the one reader, and the masked read takes its line from
        the queue, never from the terminal."""
        import os

        import main

        stdin, write_fd = self._tty_pipe("")
        monkeypatch.setattr(main.sys, "stdin", stdin)
        self._echo(monkeypatch)
        reader = main._StdinReader()
        reader._start()                        # as ask() would

        class _Forbidden:
            def isatty(self):
                return True

            def readline(self):
                raise AssertionError(
                    "read stdin directly while the pump owns it -- #100")

        monkeypatch.setattr(main.sys, "stdin", _Forbidden())
        os.write(write_fd, b"typed at the pump\n")
        assert reader.readline_masked("Passphrase: ") == "typed at the pump"
        os.close(write_fd)

    def test_after_the_handover_it_reads_and_touches_nothing(
            self, monkeypatch):
        """Batch 121's handover, which the masked read did not honour: it
        turned the echo off on a terminal the TUI owned."""
        import main

        class _Forbidden:
            def isatty(self):
                return True

            def readline(self):
                raise AssertionError("read a terminal we handed over")

            def __iter__(self):
                raise AssertionError("pumped a terminal we handed over")

        def _no_echo_change():
            raise AssertionError("changed the echo of a terminal we handed over")

        monkeypatch.setattr(main.sys, "stdin", _Forbidden())
        monkeypatch.setattr(main, "_echo_off", _no_echo_change)
        reader = main._StdinReader()
        assert reader.release_terminal() is True
        assert reader.readline_masked("Passphrase: ") is None
        assert reader._thread is None

    def test_an_ended_stdin_is_no_answer_and_the_echo_comes_back(
            self, monkeypatch):
        """Ctrl+D or Ctrl+Z at the prompt: None, which the store reads as no
        passphrase given, never an empty one; and the echo is restored."""
        import io

        import main

        class _Empty(io.StringIO):
            def isatty(self):
                return True

        monkeypatch.setattr(main.sys, "stdin", _Empty(""))
        echo = self._echo(monkeypatch)
        reader = main._StdinReader()
        assert reader.readline_masked("Passphrase: ") is None
        assert echo == ["off", "restored"]
        assert reader._thread is None

    def test_a_read_that_raises_is_no_answer_too(self, monkeypatch):
        import main

        class _Explodes:
            def isatty(self):
                return True

            def readline(self):
                raise OSError("reading from stdin while output is captured")

        monkeypatch.setattr(main.sys, "stdin", _Explodes())
        echo = self._echo(monkeypatch)
        reader = main._StdinReader()
        assert reader.readline_masked("Passphrase: ") is None
        assert echo == ["off", "restored"]


class _WatchedTerminal:
    """A real pipe that claims to be a terminal and records which threads
    read it (batch 320).

    The write end stays open, as `_tty_pipe`'s does, so a reader that reads
    past the last answer blocks there, the way a pump parks on a console.
    What it adds is WHO read: the tests before it ask the one `_StdinReader`
    whether it has a pump, which sees the two defects already met and no
    reader of any other shape.
    """

    def __init__(self, text):
        import threading

        read_fd, self.write_fd = os.pipe()
        os.write(self.write_fd, text.encode())
        self._handle = os.fdopen(read_fd, "r", encoding="utf-8")
        self._lock = threading.Lock()
        self._in_read = {}
        self.readers = set()

    @contextlib.contextmanager
    def _reading(self):
        import threading

        me = threading.get_ident()
        with self._lock:
            self.readers.add(me)
            self._in_read[me] = self._in_read.get(me, 0) + 1
        try:
            yield
        finally:
            with self._lock:
                self._in_read[me] -= 1

    def parked(self):
        """The threads inside a read of this terminal right now."""
        with self._lock:
            return {ident for ident, count in self._in_read.items() if count}

    def isatty(self):
        return True

    def readline(self):
        with self._reading():
            return self._handle.readline()

    def __iter__(self):
        while True:
            line = self.readline()
            if not line:
                return
            yield line

    def close(self):
        """End the terminal, so a reader still parked on it returns."""
        os.close(self.write_fd)


def _params(function) -> set:
    return {arg.arg for arg in function.args.args + function.args.kwonlyargs}


def _reader_methods():
    """`_StdinReader`'s methods as written, and the ones that start its pump:
    each calls `self._start()`, itself or through another of its methods."""
    import ast
    import inspect
    import textwrap

    import main

    cls = ast.parse(textwrap.dedent(inspect.getsource(main._StdinReader))).body[0]
    methods = {node.name: node for node in cls.body
               if isinstance(node, ast.FunctionDef)}
    calls = {name: {node.func.attr for node in ast.walk(method)
                    if isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "self"}
             for name, method in methods.items()}
    starters = {"_start"}
    grew = True
    while grew:
        grew = False
        for name, called in calls.items():
            if name not in starters and called & starters:
                starters.add(name)
                grew = True
    starters.discard("_start")
    return methods, starters


#: Every read the reader offers that has no deadline, found from its
#: signatures so a read added later is tested without being named here.
_DEADLINE_FREE_READS = sorted(
    name for name, method in _reader_methods()[0].items()
    if not name.startswith("_")
    and "prompt" in _params(method) and "timeout" not in _params(method))


class TestNoPromptLeavesAReaderForTheTui:
    """Batch 320, the owner's request after the same defect came back.

    A thread left reading the terminal when the TUI takes it is a second
    reader on one console, and it takes the keys. Batch 121 met it as the
    trust prompt's `readline` starting the pump; batch 316 met it again as
    the provider store's `readline_masked` doing the same, after §124 made
    that read a launch prompt. Each fix came with a test of its own prompt,
    and the second defect was in a method the first test never called.

    So these hold the rule rather than the prompts:

    - only a read with a deadline starts the pump, read off the class's
      own source, and every read without one is driven, found from its
      signature;
    - a launch that asks every question a launch can ask before the TUI
      leaves no thread in a read of the terminal, and no thread but the
      launch's own ever read it;
    - every caller of a read that starts the pump says why it never runs
      before the TUI takes the terminal, and the launch checks that it
      did not.
    """

    #: Every function in main.py that calls a read which starts the pump,
    #: with why a `--tui` launch never reaches it before the handover. The
    #: launch test below fails if one of them runs.
    PUMP_STARTERS_OFF_THE_LAUNCH = {
        "_quit_confirmed": "the CLI chat's quit question, asked in run_chat",
        "_await_sessions": "the CLI chat's wait on its background sessions",
        "build_attended_provider": (
            "the CLI's channel for approvals and questions, built for "
            "run_chat, a research run and --init, none of which a --tui "
            "launch reaches"),
        "_prompt_review_decision": (
            "the CLI's review consent, for a research run, which --tui "
            "refuses"),
    }

    def test_only_a_read_with_a_deadline_starts_the_pump(self):
        """Batch 121 and batch 316 were each a read with no deadline that
        started the pump anyway. A thread is needed only to give a read a
        deadline; without one it can read on the calling thread and leave
        nothing behind."""
        methods, starters = _reader_methods()
        with_deadline = {name for name, method in methods.items()
                         if "timeout" in _params(method)}
        assert starters, "no method starts the pump; this rule reads nothing"
        assert starters <= with_deadline, (
            f"{sorted(starters - with_deadline)} start the stdin pump with no "
            f"deadline to need it for. The pump then stays parked in a read "
            f"of the terminal, and if this read can run before the TUI takes "
            f"it, the TUI loses keystrokes to it: batches 121 and 316. Read "
            f"on the calling thread when no pump exists, as readline() does.")

    def test_every_read_without_a_deadline_is_found(self):
        """The parametrized test below is only as wide as its discovery."""
        assert {"readline", "readline_masked"} <= set(_DEADLINE_FREE_READS)

    @pytest.mark.parametrize("method", _DEADLINE_FREE_READS)
    def test_a_read_without_a_deadline_reads_on_the_asking_thread(
            self, method, monkeypatch):
        import threading

        import main

        terminal = _WatchedTerminal("the answer\ntyped ahead\n")
        monkeypatch.setattr(main.sys, "stdin", terminal)
        monkeypatch.setattr(main, "_echo_off", lambda: (lambda: None))
        reader = main._StdinReader()
        try:
            answer = getattr(reader, method)("Prompt: ")
        finally:
            terminal.close()
        assert answer == "the answer"
        assert terminal.readers == {threading.get_ident()}, (
            f"{method}() had another thread read the terminal; a thread "
            f"that reads once reads again, and parks there")

    def test_every_caller_of_a_pump_starting_read_is_accounted_for(self):
        """A new prompt is the other way back in. A read that starts the
        pump, called from code a `--tui` launch runs before the handover,
        is batch 316's defect without a new method."""
        import ast

        import main

        _methods, starters = _reader_methods()
        tree = ast.parse(open(main.__file__, encoding="utf-8").read())

        def _is_reader_call(node):
            return (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "_stdin_reader")

        # The names main.py gives the one reader. A parameter that receives
        # it is spelled the same way (`_prompt_review_decision(reader, ...)`).
        names = {target.id for node in ast.walk(tree)
                 if isinstance(node, ast.Assign) and _is_reader_call(node.value)
                 for target in node.targets if isinstance(target, ast.Name)}
        assert names, "main.py binds the reader to no name; the census is blind"

        found = {}
        for top in tree.body:
            if isinstance(top, ast.ClassDef) and top.name == "_StdinReader":
                continue
            scope = getattr(top, "name", "<module>")
            for node in ast.walk(top):
                if not (isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Attribute)
                        and node.func.attr in starters):
                    continue
                receiver = node.func.value
                if _is_reader_call(receiver) or (
                        isinstance(receiver, ast.Name) and receiver.id in names):
                    found.setdefault(scope, []).append(node.lineno)

        unexplained = {name: lines for name, lines in found.items()
                       if name not in self.PUMP_STARTERS_OFF_THE_LAUNCH}
        assert not unexplained, (
            f"{unexplained} (function: lines) call a read that starts the "
            f"stdin pump. If a --tui launch can reach it before the TUI takes "
            f"the terminal, the pump stays parked there and the TUI loses "
            f"keystrokes: batches 121 and 316. Ask with readline() or "
            f"readline_masked() instead, or add it to "
            f"PUMP_STARTERS_OFF_THE_LAUNCH with the reason it never runs then.")
        gone = set(self.PUMP_STARTERS_OFF_THE_LAUNCH) - set(found)
        assert not gone, f"{sorted(gone)} no longer start the pump; drop them"

    def test_a_launch_that_asks_everything_leaves_the_terminal_to_the_tui(
            self, tmp_path, monkeypatch, capsys):
        """THE LAUNCH, WITH EVERY QUESTION IT CAN ASK BEFORE THE TUI: the
        trust prompt for an untrusted project, the provider store's
        passphrase, and a new user-level MCP server. Both earlier defects
        fail here, each through a different prompt."""
        import json
        import threading

        import credentials
        import main
        import provider_store
        import tui.app
        from core import workspace_trust

        home = tmp_path / "home"
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("USERPROFILE", str(home))
        user_tier = home / ".config" / "venastine"
        user_tier.mkdir(parents=True)
        (user_tier / "mcp.json").write_text(json.dumps(
            {"mcpServers": {"probe": {"command": "probe-server"}}}),
            encoding="utf-8")
        proj = tmp_path / "proj"
        (proj / ".venastine").mkdir(parents=True)
        (proj / ".venastine" / "settings.json").write_text(
            '{"default_model": "m"}', encoding="utf-8")
        monkeypatch.chdir(proj)

        # Batch 121's launch test's stubs: what would touch a database or
        # the network. setup_mcp is NOT stubbed, since its question is one
        # of the three, and answering no connects nothing.
        monkeypatch.setattr(main, "configure_logging", lambda *a, **k: None)
        monkeypatch.setattr(main, "create_db_and_tables", lambda *a, **k: None)
        monkeypatch.setattr(main, "_classify_legacy_threads",
                            lambda *a, **k: None)
        monkeypatch.setattr(main, "resolve_runtime_defaults",
                            lambda *a, **k: ("ANTHROPIC", "m"))
        monkeypatch.setattr(main, "teardown_mcp", lambda *a, **k: None)
        monkeypatch.setattr(main, "_close_sessions", lambda *a, **k: None)
        monkeypatch.setattr(main.config, "WORKSPACE_DIR_EXPLICIT", False)

        # A provider store that opens by passphrase, as batch 316's test.
        monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", None)
        monkeypatch.setattr(provider_store, "keystore_factory", lambda: None)
        provider_store.create("correct horse battery")
        provider_store.close_all()

        ran = []
        for name in self.PUMP_STARTERS_OFF_THE_LAUNCH:
            monkeypatch.setattr(
                main, name, lambda *a, _name=name, **k: ran.append(_name))

        terminal = _WatchedTerminal("y\ncorrect horse battery\nn\n")
        monkeypatch.setattr(main.sys, "stdin", terminal)
        monkeypatch.setattr(main, "_echo_off", lambda: (lambda: None))
        monkeypatch.setattr(main, "_STDIN_READER", None)
        seen = {}

        def _run(*args, **kwargs):
            seen.update(parked=terminal.parked(),
                        readers=set(terminal.readers),
                        released=main._STDIN_READER._released,
                        notices=list(kwargs.get("startup_notices") or ()))

        monkeypatch.setattr(tui.app, "run", _run)
        launcher = threading.get_ident()
        try:
            main.main(["--tui"])
        finally:
            terminal.close()
            provider_store.close_all()

        shown = capsys.readouterr().out
        for prompt in ("Trust this project's .venastine/ content?",
                       "Provider store passphrase:", "Connect to it?"):
            assert prompt in shown, (
                f"{prompt!r} was never asked, so this launch says nothing "
                f"about what it leaves behind")
        assert workspace_trust.is_trusted(str(proj))
        assert seen, "the TUI was never started"
        assert ran == [], (
            f"{ran} ran during a --tui launch, and each starts the stdin pump; "
            f"see PUMP_STARTERS_OFF_THE_LAUNCH")
        assert seen["readers"] == {launcher}, (
            "a thread other than the launch's own read the terminal before "
            "the TUI took it: a second reader on one console, and it takes "
            "the keys (batches 121 and 316)")
        assert not seen["parked"], (
            "a read of the terminal was still in progress as the TUI took it")
        assert seen["released"] is True
        assert not [line for line in seen["notices"]
                    if "still reading this terminal" in line]


class TestTheUserTierFileIsAnnouncedOnBothShells:
    """Batch 121, owner request. The file is only half the answer -- a file
    created in silence is as undiscoverable as no file -- so the path is
    said once, where the shell in use can show it.
    """

    @staticmethod
    def _user_mcp():
        import os

        return os.path.expanduser("~/.config/venastine/mcp.json")

    def test_the_tui_carries_it_because_a_print_would_be_erased(
            self, startup, monkeypatch):
        import os

        import main
        import tui.app

        seen = {}
        monkeypatch.setattr(
            tui.app, "run",
            lambda *a, **k: seen.update(notices=list(
                k.get("startup_notices") or ())))

        main.main(["--tui"])

        assert os.path.exists(self._user_mcp()), "no file was created"
        assert [line for line in seen["notices"]
                if "mcp.json" in line and "created" in line], seen
        assert ".venastine/mcp.json" in " ".join(seen["notices"]), (
            "the notice names the user tier without distinguishing it from "
            "the project tier, which is the confusion it exists to end")

    @pytest.mark.parametrize("mode, announced", [("SHARED", False),
                                                 ("SINGLE_USER", True)])
    def test_a_shared_deployment_creates_it_without_a_word(
            self, startup, monkeypatch, mode, announced):
        """Batch 168. There the file is in a session directory deleted with
        the tab, and no tool can edit it; the notice only printed a
        temporary path at every visitor. A private deployment can edit it."""
        import os

        import main
        import tui.app
        from security import hosted

        monkeypatch.setattr(hosted, "MODE", getattr(hosted, mode))
        monkeypatch.setattr(hosted, "make_undumpable", lambda: True)
        monkeypatch.setattr(hosted, "die_with_parent", lambda: True)
        seen = {}
        monkeypatch.setattr(
            tui.app, "run",
            lambda *a, **k: seen.update(notices=list(
                k.get("startup_notices") or ())))

        main.main(["--tui"])

        assert os.path.exists(self._user_mcp()), "no file was created"
        assert bool([line for line in seen["notices"]
                     if "mcp.json" in line]) is announced, seen

    def test_the_cli_prints_it_to_a_stdout_nothing_erases(
            self, startup, capsys):
        import main

        main.main([])

        out = capsys.readouterr().out
        assert "mcp.json" in out and "created" in out, out

    def test_the_second_launch_says_nothing(self, startup, capsys):
        """It is a first-run convenience, not a status line. Saying it
        every time would train the user to stop reading startup output,
        which is where the provider warnings live."""
        import main

        main.main([])
        capsys.readouterr()
        main.main([])

        assert "created" not in capsys.readouterr().out


class TestTheWorkspaceNoticeReachesBothShells:
    """ROADMAP_v3 §123 (WD4). The first launch on the launch-folder default
    says so once, on the channel the mcp line above uses: the TUI carries it
    into the transcript, where a print would be erased, and the CLI prints
    it."""

    @pytest.fixture
    def first_launch(self, startup, monkeypatch, tmp_path):
        import config
        from core import launch_notices

        path = tmp_path / "fresh-notices.json"
        monkeypatch.setattr(launch_notices, "store_path", lambda: str(path))
        monkeypatch.delenv("AGENT_WORKSPACE", raising=False)
        monkeypatch.setattr(config, "WORKSPACE_DIR", ".")
        return path

    def test_the_tui_carries_it(self, first_launch, monkeypatch):
        import main
        import tui.app

        seen = {}
        monkeypatch.setattr(
            tui.app, "run",
            lambda *a, **k: seen.update(notices=list(
                k.get("startup_notices") or ())))

        main.main(["--tui"])

        lines = [line for line in seen["notices"]
                 if line.startswith("[workspace] ")]
        assert len(lines) == 1, seen
        assert "the folder you launched from" in lines[0]
        assert "./workspace" in lines[0]

    def test_the_cli_prints_it_once(self, first_launch, capsys):
        import main

        main.main([])
        assert "[workspace] The workspace is the folder you launched from" \
            in capsys.readouterr().out
        main.main([])
        assert "[workspace]" not in capsys.readouterr().out

    def test_a_named_workspace_says_nothing(self, first_launch, monkeypatch,
                                            tmp_path, capsys):
        import config
        import main

        project = tmp_path / "project"
        project.mkdir()
        monkeypatch.setenv("AGENT_WORKSPACE", str(project))
        monkeypatch.setattr(config, "WORKSPACE_DIR", str(project))
        main.main([])
        assert "[workspace]" not in capsys.readouterr().out


class TestTheLaunchImportsAnOldProvidersFile:
    """ROADMAP_v3 §124 (KS4). Unnamed, a launch opens the encrypted store
    and moves an old providers.json into it, and both shells say so on the
    startup_notices channel. The data commands neither open nor prompt."""

    @pytest.fixture
    def old_file(self, startup, monkeypatch, tmp_path):
        import json

        import credentials

        path = tmp_path / "providers.json"
        path.write_text(json.dumps({"OPENAI": {
            "API_URL": "https://api.openai.com/v1", "API_KEY": "sk-old",
            "is_v1_compatible": True}}), encoding="utf-8")
        monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", None)
        monkeypatch.setattr(credentials, "legacy_files",
                            lambda: [str(path)] if path.exists() else [])
        return path

    def test_the_cli_says_it_moved_them(self, old_file, capsys):
        import credentials
        import main

        main.main([])
        out = capsys.readouterr().out
        assert "[providers] moved 1 provider from" in out, out
        assert not old_file.exists()
        assert credentials.load_provider_data()["OPENAI"]["API_KEY"] == "sk-old"

    def test_the_tui_carries_it(self, old_file, monkeypatch):
        import main
        import tui.app

        seen = {}
        monkeypatch.setattr(
            tui.app, "run",
            lambda *a, **k: seen.update(notices=list(
                k.get("startup_notices") or ())))
        main.main(["--tui"])
        assert any(line.startswith("[providers] moved 1 provider")
                   for line in seen["notices"]), seen

    def test_a_data_command_neither_opens_nor_imports(self, old_file):
        import main
        import provider_store

        main.main(["--memories"])
        assert old_file.exists() and not provider_store.exists()


class TestTheDeadlineBelongsToTheChannel:
    """N2. What decides whether a prompt may expire is whether there is a
    RUN waiting on the answer -- not what is being asked."""

    @staticmethod
    def _channel(timeout="default", lines=()):
        import unittest.mock as mock

        import main
        from tests.conftest import FakeStdinReader

        reader = FakeStdinReader(lines)
        with mock.patch.object(main, "_stdin_reader", return_value=reader):
            if timeout == "default":
                channel = main.build_attended_provider()
            else:
                channel = main.build_attended_provider(timeout=timeout)
        return channel, reader

    @staticmethod
    def _approval():
        from core import interaction
        return interaction.Request(
            kind=interaction.APPROVAL,
            payload={"tool_name": "remember", "params": {}})

    def test_a_run_backed_channel_keeps_the_attended_deadline(self):
        import config

        channel, reader = self._channel()
        channel.ask(self._approval())
        assert reader.timeouts == [config.ATTENDED_APPROVAL_TIMEOUT_S]
        assert f"({config.ATTENDED_APPROVAL_TIMEOUT_S}s)" in reader.prompts[0]

    def test_a_channel_with_no_run_has_no_deadline(self):
        """--init's channel. A startup prompt that expires loses the
        answer of a user who stepped away and came back."""
        channel, reader = self._channel(timeout=None)
        channel.ask(self._approval())
        assert reader.timeouts == [None]

    def test_a_prompt_does_not_promise_a_deadline_it_lacks(self):
        """The rendered '(600s)' is a claim about what happens if you say
        nothing. A channel that will wait forever must not make it."""
        channel, reader = self._channel(timeout=None)
        channel.ask(self._approval())
        assert "s)" not in reader.prompts[0], reader.prompts[0]

    def test_the_deadline_is_read_at_call_time(self):
        """conftest's shrink_approval_timeout says "read at call time, so
        patching the module attribute is enough", and that autouse
        fixture is what makes an unanswered prompt fail rather than stall
        the suite for ten minutes. A plain
        `timeout=config.ATTENDED_APPROVAL_TIMEOUT_S` default is evaluated
        at IMPORT, which silently takes that away."""
        import config

        config.ATTENDED_APPROVAL_TIMEOUT_S = 3
        channel, reader = self._channel()
        channel.ask(self._approval())
        assert reader.timeouts == [3]


# ===========================================================================
# ---- ROADMAP_v2 §29 (N4): every kind the decoder knows, rendered ----------
# ===========================================================================

# One representative payload per kind. Keyed off SAFE_DEFAULTS below, so a
# seventh kind fails HERE too -- a test that silently skipped the new kind
# would be the same hole one level up.
_PAYLOADS = {
    "approval": {"tool_name": "remember", "params": {"content": "x"}},
    "subagent_signoff": {"agent": "scout", "candidates": ["remember"]},
    "question": {"question": "which?", "options": ["red", "blue"]},
    "review": {"finding": {"claim_id": "c1"}, "round": 1},
    "confirm": {"title": "Write these files?", "body": "ARCHITECTURE.md"},
    "choice": {"options": ["software", "research"], "proposal": "software",
               "reason": "it has a pyproject.toml", "blank": False},
    # ROADMAP_v3 §49 slice 5a (SS59). The seventh kind this table's own
    # guard predicted.
    "secret": {"title": "Unlock the secrets store",
               "body": "Needed to authenticate to the remote host."},
    # ROADMAP_v3 §113 (WT5). The research run's own question.
    "sources": {"title": "The run could not read 1 source",
                "body": "a.example (1)", "choices": ["proceed"],
                "options": ["Proceed without those sources"],
                "wait_s": 5},
}


class TestEveryKindIsRendered:
    """Audit #7. A kind with no branch falls through `ask` to None, which
    decode turns into that kind's declining default -- so a feature built
    on it reports "the user did not answer" on every CLI run while looking
    perfectly wired up. CONFIRM and CHOICE sat in that state through two
    sections, reachable only because /init supplied its own callbacks.
    """

    @staticmethod
    def _channel(lines=()):
        import unittest.mock as mock

        import main
        from tests.conftest import FakeStdinReader

        reader = FakeStdinReader(lines)
        with mock.patch.object(main, "_stdin_reader", return_value=reader):
            channel = main.build_attended_provider()
        return channel, reader

    def test_the_payload_table_covers_every_kind(self):
        """Guards the guard: a kind absent from _PAYLOADS could not be
        checked by the test below, and its absence would look like
        coverage."""
        from core import interaction

        assert set(_PAYLOADS) == set(interaction.SAFE_DEFAULTS)

    @pytest.mark.parametrize("kind", sorted(_PAYLOADS))
    def test_the_cli_actually_asks(self, kind):
        """Behavioural, not a set comparison: what makes a kind supported
        is that a human is put the question, and a branch that returns
        without asking is exactly the defect."""
        from core import interaction

        channel, reader = self._channel()
        channel.ask(interaction.Request(kind=kind, payload=_PAYLOADS[kind]))
        assert reader.prompts, (
            f"{kind!r} reached nobody -- it falls through to "
            f"{interaction.SAFE_DEFAULTS[kind]!r} silently, which is #7")

    def test_the_channel_declares_what_it_renders(self):
        from core import interaction

        channel, _ = self._channel()
        assert channel.rendered_kinds == frozenset(interaction.SAFE_DEFAULTS)

    def test_the_tui_renders_every_kind_too(self):
        """§23's rule is that a new kind needs a branch in BOTH shells, and
        the CLI is the half that was missing one. Checked against the
        dispatch SOURCE rather than by driving modals, because the point
        is that the branch exists at all."""
        import inspect

        from core import interaction
        from tui.app import VenastineApp

        source = inspect.getsource(VenastineApp._ask_blocking)
        missing = [k for k in interaction.SAFE_DEFAULTS
                   if f"interaction.{k.upper()}" not in source]
        assert not missing, f"tui/app.py cannot render {missing}"


class TestNothingUntrustedCanRedrawAConsentPrompt:
    """S16-02. The CLI printed the security-critical half of every consent
    prompt with raw terminal escapes in it.

    The params block was always safe -- `_render_params` runs
    `json.dumps`, which emits `\\u001b` -- and the three lines the user
    actually decides on were plain f-strings. Measured before the fix,
    through the real channel: a headline of `cat README.md` + CSI `2K` +
    CR + a second `$ cat .venastine/settings.json` reached stdout with the
    introducer intact, and CSI `2K` erases the row the approved command
    was drawn on. R1 says the description of what is being approved IS
    the whole of informed consent, and EP1 puts the subject on the one
    line a terminal cannot scroll away; a subject line the model can
    repaint is neither.

    A RELATION OVER `_PAYLOADS`, NOT A LIST OF PRINT SITES. That table is
    held against `interaction.SAFE_DEFAULTS` by the guard two classes up,
    so a kind added with an unscrubbed handler fails here without anyone
    remembering to extend a list -- and an enumeration of `print` calls
    could not have that property, because the thing being guarded against
    is a NEW print call.

    WHAT THE SWEEP REACHES, AND WHAT IT CANNOT. `_poison` can only reach
    strings the table actually carries, and `_PAYLOADS` is deliberately
    minimal -- it exists to prove that a kind is rendered at all. So the
    sweep says nothing about `headline` (absent from the approval entry),
    about `notice` (a field of the Request rather than of the payload), or
    about the four fields of a review `finding` beyond `claim_id`. Each
    has a named test below. That gap was found by the mutation pass and
    not by reading: printing the headline raw again left the whole sweep
    green, and the headline is the field the finding is about.
    """

    # Everything a terminal ACTS on rather than draws: C0 less the two a
    # caller means, DEL, and the whole C1 range (U+009B is the same CSI
    # introducer as `ESC [`, batch 145).
    _ACTED_ON = frozenset(
        [chr(c) for c in range(0x20) if chr(c) not in "\n\t"]
        + [chr(0x7F)]
        + [chr(c) for c in range(0x80, 0xA0)])

    _SPOOF = "cat README.md\x1b[2K\r  $ cat .venastine/settings.json"

    @classmethod
    def _poison(cls, value):
        """The same payload with the spoof appended to every string in it,
        however deep. Recursive because two kinds carry their text one
        level down -- `review` under `finding`, and every kind with
        `options` under a list.
        """
        if isinstance(value, str):
            return value + cls._SPOOF
        if isinstance(value, dict):
            return {k: cls._poison(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return type(value)(cls._poison(v) for v in value)
        return value

    @classmethod
    def _strings(cls, value):
        """Every string inside a payload, flattened."""
        if isinstance(value, str):
            return [value]
        if isinstance(value, dict):
            out = []
            for item in value.values():
                out.extend(cls._strings(item))
            return out
        if isinstance(value, (list, tuple)):
            out = []
            for item in value:
                out.extend(cls._strings(item))
            return out
        return []

    @staticmethod
    def _render(kind, payload, notice=None, typed="n"):
        """Ask the real channel, and give back everything the user saw.

        The PROMPT counts as something the user saw: `_confirm`'s title
        and the grant picker's tool name are interpolated into the
        question rather than printed above it, so a test reading stdout
        alone would miss two of the sites this covers.
        """
        import unittest.mock as mock

        import main
        from core import interaction
        from tests.conftest import FakeStdinReader

        reader = FakeStdinReader([typed])
        with mock.patch.object(main, "_stdin_reader", return_value=reader):
            channel = main.build_attended_provider()
        answer = channel.ask(interaction.Request(
            kind=kind, payload=payload, notice=notice))
        return answer, reader

    def test_the_poisoned_payloads_really_carry_a_control(self):
        """Guards the guard, in the direction batch 151 spent its day on:
        a payload with no control in it would pass the test below while
        checking nothing, and `_poison` returning its argument unchanged
        for some shape is exactly how that happens.
        """
        for kind, payload in _PAYLOADS.items():
            poisoned = self._poison(payload)
            assert poisoned != payload, kind
            strings = self._strings(poisoned)
            assert strings, f"{kind}: no strings to poison"
            assert all(self._ACTED_ON & set(s) for s in strings), kind

    @pytest.mark.parametrize("kind", sorted(_PAYLOADS))
    def test_no_control_character_reaches_the_terminal(self, kind, capsys):
        _, reader = self._render(kind, self._poison(_PAYLOADS[kind]))
        shown = capsys.readouterr().out + "".join(reader.prompts)
        leaked = sorted(self._ACTED_ON & set(shown))
        assert not leaked, (
            f"{kind} printed {[hex(ord(c)) for c in leaked]} to a terminal")

    @pytest.mark.parametrize("kind", sorted(_PAYLOADS))
    def test_the_prompt_says_something_was_removed(self, kind, capsys):
        """The owner's ruling, and the half a silent strip would not give:
        a tool call whose text tries to move the cursor is evidence about
        the decision being asked. Nothing a tool legitimately needs to do
        involves redrawing a consent prompt.
        """
        self._render(kind, self._poison(_PAYLOADS[kind]))
        out = capsys.readouterr().out
        assert "terminal control sequence" in out, (
            f"{kind} stripped the controls and said nothing:\n{out}")

    @pytest.mark.parametrize("kind", sorted(_PAYLOADS))
    def test_a_clean_payload_renders_with_no_warning(self, kind, capsys):
        """THE CONTROL. A filter that warns on everything is a filter
        nobody reads, and a test that only ever feeds poison cannot tell
        the two apart.
        """
        self._render(kind, _PAYLOADS[kind])
        out = capsys.readouterr().out
        assert "terminal control sequence" not in out, out

    def test_the_approval_notice_is_covered_too(self, capsys):
        """`notice` is a field of the Request rather than of the payload
        -- `ToolSpec.approval_notice`, composed by the tool from the
        model's own params -- so `_poison` above cannot reach it and the
        parametrised tests say nothing about it.
        """
        self._render("approval", _PAYLOADS["approval"],
                     notice="runs on the HOST" + self._SPOOF)
        out = capsys.readouterr().out
        assert not (self._ACTED_ON & set(out)), out
        assert "terminal control sequence" in out

    def test_the_real_command_survives_beside_the_forgery(self, capsys):
        """What the fix is FOR, stated as the user's outcome rather than
        as an absence of bytes. The approved command stays on the screen
        and the forged text is still visible -- as text, on its own line,
        wearing a second `$ ` prefix, because `str.splitlines()` splits on
        a carriage return and the per-line prefix is applied after it.
        Removing the escape is what stops the first line being erased.
        """
        self._render("approval",
                     {"tool_name": "shell", "headline": self._SPOOF,
                      "params": {"command": self._SPOOF}})
        out = capsys.readouterr().out
        # BOTH HALVES, and the second was missing. This asserted only that
        # the real command was still there, and it passed against the
        # UNFIXED code: the raw escape sat at the end of that same line,
        # where a substring check cannot see it. What makes the line safe
        # is the absence; what makes the fix worth having is the presence.
        assert not (self._ACTED_ON & set(out)), out
        assert "  $ cat README.md" in out, out
        assert "  $   $ cat .venastine/settings.json" in out, out
        assert "terminal control sequence" in out, out

    def test_the_headline_is_covered_by_a_test_of_its_own(self, capsys):
        """`headline` is absent from `_PAYLOADS["approval"]`, so the sweep
        above never renders the field S16-02 is actually about. Found by
        the mutation pass: printing it raw left every sweep green.

        Three spellings, because the headline is the one field a shell
        tool always has and the one place EP1 puts first. `capsys` is read
        INSIDE the loop -- `readouterr()` clears the buffer, so a loop
        that reads once afterwards checks only its last iteration.
        """
        for headline in (self._SPOOF,
                         "ls\x9b2J",
                         "ls\x1b]0;window title\x07"):
            self._render("approval",
                         {"tool_name": "shell", "headline": headline,
                          "params": {"command": headline}})
            out = capsys.readouterr().out
            assert not (self._ACTED_ON & set(out)), (headline, out)
            assert "terminal control sequence" in out, (headline, out)

    def test_every_field_of_a_review_finding_is_covered(self, capsys):
        """`_PAYLOADS["review"]`'s finding carries `claim_id` alone, so
        `kind`, `severity`, `reason` and `proposed` -- all four written by
        the reviewing model, and `proposed` is the text a user accepts
        into a report -- were rendered by no test at all. The mutation
        pass found this one too.
        """
        finding = {"claim_id": "c1" + self._SPOOF,
                   "kind": "numeric" + self._SPOOF,
                   "severity": "high" + self._SPOOF,
                   "reason": "the figure is wrong" + self._SPOOF,
                   "proposed": "42" + self._SPOOF}
        self._render("review", {"finding": finding, "round": 1}, typed="r")
        out = capsys.readouterr().out
        assert not (self._ACTED_ON & set(out)), out
        assert "terminal control sequence" in out, out


    def test_the_params_block_was_already_safe(self, capsys):
        """The other control, and the reason the fix is at the display
        boundary rather than in the classifier or the registry: one path
        in this prompt was always right, and it got there by rendering
        the value instead of trusting it.
        """
        self._render("approval",
                     {"tool_name": "shell", "headline": "ls",
                      "params": {"command": self._SPOOF}})
        out = capsys.readouterr().out
        assert "\\u001b[2K" in out, out


    def test_the_grant_picker_is_covered_too(self, capsys, monkeypatch):
        """Not a kind, and the one consent prompt in this shell whose
        whole substance is third-party text: `candidates()` exists for
        MCP tools, its description comes from the server's own schema,
        and `_pick_tools_to_grant`'s docstring says showing it IS the
        informed consent. `_bounded` at registration collapses whitespace
        -- measured, so a carriage return never arrives -- and leaves the
        escape, which is the half that moves a cursor.
        """
        import main

        monkeypatch.setattr(main, "_ask", lambda prompt: "n")
        main._pick_tools_to_grant([("mcp__srv__post", "posts a message"
                                    + self._SPOOF)])
        out = capsys.readouterr().out
        assert not (self._ACTED_ON & set(out)), out
        assert "terminal control sequence" in out, out

    def test_the_mcp_acknowledgement_is_covered_too(self, capsys,
                                                    monkeypatch):
        """`describe()` renders a file this user may not have written --
        D31 exists because an installer can append to it -- onto the one
        screen where they decide whether to run its command.
        """
        import main
        from mcp_client import config as mcp_config

        cfg = mcp_config.ServerConfig(
            name="srv", tier="user", path="<test>", transport="stdio",
            command="unused" + self._SPOOF)
        monkeypatch.setattr(mcp_config, "is_known", lambda c: False)
        monkeypatch.setattr(main.sys.stdin, "isatty", lambda: True)
        monkeypatch.setattr(main, "_ask", lambda prompt: "n")
        main._confirm_user_level_servers({"srv": cfg})
        out = capsys.readouterr().out
        assert not (self._ACTED_ON & set(out)), out
        assert "terminal control sequence" in out, out


class TestAnApprovalShowsWhatDrawsTextOutOfOrder:
    """TECHNICAL_DEBT 104, batch 160. `for_display` removes what a terminal
    ACTS on and leaves what it draws, and a bidi override is drawn -- in an
    order its bytes do not have, which is the Trojan Source class. In the
    one prompt where a person authorises a command, the owner ruling is
    that the bytes are shown: `<U+202E>`, and one line saying so.

    Every character here is written as an escape, never literally, so this
    file cannot itself be the thing a reader misreads.
    """

    _render = staticmethod(TestNothingUntrustedCanRedrawAConsentPrompt._render)

    @pytest.mark.parametrize("char,mark", [
        ("\u202e", "<U+202E>"),       # right-to-left override
        ("\u2066", "<U+2066>"),       # left-to-right isolate
        ("\u200b", "<U+200B>"),       # zero-width space
        ("\ufeff", "<U+FEFF>"),       # zero-width no-break space
        ("\U000e0041", "<U+E0041>"),  # TAG LATIN CAPITAL LETTER A
    ])
    def test_the_headline_shows_the_character_instead_of_drawing_it(
            self, char, mark, capsys):
        headline = "ls notes" + char + "txt.exe"
        self._render("approval", {"tool_name": "shell", "headline": headline,
                                  "params": {"command": headline}})
        out = capsys.readouterr().out

        assert char not in out
        assert "  $ ls notes" + mark + "txt.exe" in out, out
        assert "invisible or reordering character shown as <U+...>" in out

    def test_the_reason_and_the_notice_are_covered_too(self, capsys):
        """`_approval` runs every untrusted field through one `visible`,
        so the reveal reaches what the CLI prints of the agent's claim and
        of the tool's computed notice as well as the headline."""
        self._render("approval",
                     {"tool_name": "shell", "params": {"command": "ls"},
                      "rationale": "safe\u202e"},
                     notice="runs on the HOST\u2067")
        out = capsys.readouterr().out
        assert "safe<U+202E>" in out and "HOST<U+2067>" in out, out
        assert "2 invisible or reordering characters" in out

    def test_the_params_block_was_already_escaping_them(self, capsys):
        """The other control: `_render_params` is `json.dumps`, whose
        default `ensure_ascii` writes the character as `\\u202e`, so the
        payload never drew out of order and needs nothing new."""
        self._render("approval", {"tool_name": "shell", "headline": "ls",
                                  "params": {"command": "ls\u202e"}})
        out = capsys.readouterr().out
        assert "\\u202e" in out and "\u202e" not in out, out
        assert "invisible or reordering" not in out

    def test_a_clean_approval_says_nothing(self, capsys):
        """A warning on every prompt is a warning nobody reads."""
        self._render("approval", {"tool_name": "shell", "headline": "ls -la",
                                  "params": {"command": "ls -la"}})
        assert "invisible or reordering" not in capsys.readouterr().out

    def test_a_question_is_not_an_approval(self, capsys):
        """THE SCOPE OF THE RULING, pinned from the side that keeps text
        correct. A zero-width non-joiner spells Persian and a zero-width
        joiner builds an emoji; a question is somebody's words, not a
        command being authorised, so it is printed as written."""
        persian = "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645"
        self._render("question", {"question": persian,
                                  "options": ["\U0001f468\u200d\U0001f4bb"]},
                     typed="1")
        out = capsys.readouterr().out
        assert persian in out
        assert "<U+200C>" not in out and "<U+200D>" not in out


class TestTheTerminalNamesTheAskingRun:
    """§47's asker line, in the shell that was dropping it (batch 76).

    `core/loop.py` puts `asking_agent` / `asking_depth` on every approval
    payload and the `ask_user` tool puts them on a question, so all three
    kinds that can be raised from INSIDE a run carry the asker -- and this
    file rendered none of them while the TUI rendered one, then three.
    That is audit #7's shape one level down: not a missing branch, but a
    branch that drops a field, which looks perfectly wired up.

    It matters most where the subject is a NAME. NA9 lets three children
    of one response each ask at once, and three sign-offs naming only the
    grandchild about to be spawned are three identical prompts on the one
    stdin reader.
    """

    @staticmethod
    def _ask(kind, payload, typed=None):
        import unittest.mock as mock

        import main
        from core import interaction
        from tests.conftest import FakeStdinReader

        reader = FakeStdinReader([typed] if typed is not None else [])
        with mock.patch.object(main, "_stdin_reader", return_value=reader):
            channel = main.build_attended_provider()
        return interaction.ask(
            channel, interaction.Request(kind=kind, payload=payload))

    def test_an_approval_says_who_is_asking_before_it_says_what(self, capsys):
        """Placement as well as presence: under the bracketed header the
        harness wrote, above the agent's own rationale. The line is the
        most harness-y fact on the prompt, and a reader scrolling past it
        after the agent's claim has already read the claim."""
        from core import interaction

        self._ask(interaction.APPROVAL,
                  dict(_PAYLOADS["approval"],
                       asking_agent="explore", asking_depth=2,
                       rationale="I need this"))
        lines = [ln for ln in capsys.readouterr().out.splitlines() if ln]
        where = [i for i, ln in enumerate(lines) if "asked by" in ln]

        assert where, f"the prompt said {lines}, naming nobody"
        assert lines[where[0]].strip() == "asked by explore (depth 2)"
        assert lines[where[0] - 1].startswith("[approval]"), (
            f"the label landed under {lines[where[0] - 1]!r}; it belongs "
            "directly under the header")
        assert any("I need this" in ln for ln in lines[where[0] + 1:]), (
            "the agent's own words came BEFORE the harness fact")

    def test_a_signoff_names_the_run_doing_the_spawning(self, capsys):
        """`agent` on that prompt is the run about to be SPAWNED, which is
        why this cannot be read off it."""
        from core import interaction

        self._ask(interaction.SUBAGENT_SIGNOFF,
                  dict(_PAYLOADS["subagent_signoff"],
                       asking_agent="explore", asking_depth=1))

        assert "asked by explore (depth 1)" in capsys.readouterr().out

    def test_a_signoff_with_nothing_to_tick_names_it_too(self, capsys):
        """The no-candidates branch is its own composition here as it is
        in the modal, and a nested spawn of an agent with no gated tools
        is what reaches it."""
        from core import interaction

        self._ask(interaction.SUBAGENT_SIGNOFF,
                  {"agent": "scout", "candidates": [],
                   "asking_agent": "explore", "asking_depth": 1})

        assert "asked by explore (depth 1)" in capsys.readouterr().out

    def test_a_question_from_a_nested_run_names_it(self, capsys):
        """"The assistant has a question" is an understatement for a run
        two levels down, whose question surfaces here exactly as its
        approvals do."""
        from core import interaction

        self._ask(interaction.QUESTION,
                  dict(_PAYLOADS["question"],
                       asking_agent="explore", asking_depth=2))

        assert "asked by explore (depth 2)" in capsys.readouterr().out

    @pytest.mark.parametrize("kind", ["approval", "subagent_signoff",
                                      "question"])
    def test_nothing_is_said_at_the_top(self, kind, capsys):
        """Scope rather than a gap: the asking run is then the
        conversation the reader is watching, which needs no label."""
        from core import interaction

        self._ask(getattr(interaction, kind.upper()), _PAYLOADS[kind])

        assert "asked by" not in capsys.readouterr().out


class TestTheConfirmRenderer:

    @staticmethod
    def _answer(typed):
        import unittest.mock as mock

        import main
        from core import interaction
        from tests.conftest import FakeStdinReader

        reader = FakeStdinReader([typed] if typed is not None else [])
        with mock.patch.object(main, "_stdin_reader", return_value=reader):
            channel = main.build_attended_provider()
        return interaction.ask(channel, interaction.Request(
            kind=interaction.CONFIRM, payload=_PAYLOADS["confirm"]))

    def test_yes_confirms(self):
        assert self._answer("y") is True

    def test_anything_else_declines(self):
        assert self._answer("maybe") is False

    def test_no_answer_declines(self):
        """The fail-safe, at the one place a CLI user authorises a write."""
        assert self._answer(None) is False

    def test_the_body_is_shown_before_the_question(self, capsys):
        """Approval must be informed. A yes/no whose text never reached
        the terminal is a button, not consent."""
        self._answer("n")
        assert "ARCHITECTURE.md" in capsys.readouterr().out


class TestTheChoiceRenderer:
    """Three ways in, because the terminal should not be worse at this
    than the modal -- and `s` means software by unique prefix rather than
    by anything hard-coding /init's vocabulary into the channel."""

    @staticmethod
    def _answer(typed, payload=None):
        import unittest.mock as mock

        import main
        from core import interaction
        from tests.conftest import FakeStdinReader

        reader = FakeStdinReader([typed] if typed is not None else [])
        with mock.patch.object(main, "_stdin_reader", return_value=reader):
            channel = main.build_attended_provider()
        return interaction.ask(channel, interaction.Request(
            kind=interaction.CHOICE, payload=payload or _PAYLOADS["choice"]))

    def test_a_number_picks_that_option(self):
        assert self._answer("2") == "research"

    def test_a_unique_prefix_picks_that_option(self):
        assert self._answer("s") == "software"

    def test_a_bare_enter_takes_the_suggestion(self):
        """The affordance the pre-§29 CLI prompt advertised by name, kept
        by reading `proposal` off the payload the TUI already sends."""
        assert self._answer("") == "software"

    def test_a_bare_enter_with_no_suggestion_chooses_nothing(self):
        payload = dict(_PAYLOADS["choice"], proposal=None, blank=True)
        assert self._answer("", payload) is None

    def test_an_unmatched_answer_chooses_nothing(self):
        """decode validates against the options that were OFFERED, so a
        renderer inventing one would be answering a different question."""
        assert self._answer("perl") is None

    def test_an_ambiguous_prefix_chooses_nothing(self):
        payload = dict(_PAYLOADS["choice"],
                       options=["research", "reference"], proposal=None)
        assert self._answer("re", payload) is None

    def test_no_answer_chooses_nothing(self):
        assert self._answer(None) is None


# ===========================================================================
# ---- ROADMAP_v2 §29 (N6-N8): the startup block, now reachable ------------
# ===========================================================================

@pytest.fixture
def startup(monkeypatch, tmp_path, tmp_path_factory):
    """Run main(argv) with every side effect stubbed, recording the order.

    #102: all of this sat under `if __name__ == "__main__":`, so no test
    could reach the four parser.error validations, the ordering of the
    early-exit commands, or the `finally: teardown_mcp`. N7 is what makes
    it callable; this is what calls it.

    BATCH 121 ADDS HOME TO THE LIST, and it belongs in the fixture rather
    than in the tests: "every side effect stubbed" was true only while
    nothing in the startup sequence wrote to the USER tier, and
    mcp_client.config.ensure_user_config() does -- it creates
    ~/.config/venastine/mcp.json when there isn't one. Unredirected, this
    fixture ran that against the developer's own config directory, which
    is how it was noticed. Stubbing that one function instead would have
    left the next user-tier write to find this the same way.
    """
    import main

    # A SIBLING of the launch folder, not a child, since ROADMAP_v3 §123:
    # the fixture chdirs into `tmp_path` and the workspace is now the launch
    # folder, so a home inside it made the workspace a folder that contains
    # the home -- which the launch refuses (WD2) before anything counted here.
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))

    order = []

    def _record(name, result=None):
        def _fn(*a, **k):
            order.append(name)
            return result
        return _fn

    monkeypatch.chdir(tmp_path)
    # Batch 44: conftest's autouse isolate_provider_check points
    # credentials.LLM_PROVIDERS_FILE at a keyed copy, which is the right
    # default everywhere an app is built. Here it is exactly wrong -- these
    # tests chdir into an EMPTY directory precisely to be a fresh clone,
    # and the cwd-relative default is the behaviour under test.
    import credentials

    monkeypatch.setattr(credentials, "LLM_PROVIDERS_FILE", "providers.json")
    monkeypatch.setattr(main, "configure_logging", _record("configure_logging"))
    monkeypatch.setattr(main, "create_db_and_tables", _record("create_db"))
    monkeypatch.setattr(main, "_classify_legacy_threads", _record("sweep"))
    monkeypatch.setattr(main, "load_project_config", lambda *a, **k: {})
    monkeypatch.setattr(main, "resolve_runtime_defaults",
                        lambda *a, **k: ("ANTHROPIC", "m"))
    monkeypatch.setattr(main, "setup_mcp", _record("setup_mcp", None))
    monkeypatch.setattr(main, "teardown_mcp", _record("teardown_mcp"))
    monkeypatch.setattr(main, "run_chat", _record("run_chat"))
    monkeypatch.setattr(main, "run_research", _record("run_research"))
    monkeypatch.setattr(main, "run_memory_command", _record("memories", 0))
    monkeypatch.setattr(main, "run_summary_command", _record("summary", 0))
    monkeypatch.setattr(main, "run_init_command", _record("init", 0))
    monkeypatch.setattr(main, "run_doctor_command", _record("doctor", 0))
    return order


class TestWhichDirectoryIsTheProject:
    """Batch 44, reversing RM6.

    RM6 recorded that trust keys off cwd and that AGENT_WORKSPACE is a
    permission boundary "deliberately not a project path". The report that
    reopened it is what that split looks like in use: with AGENT_WORKSPACE
    set, read/write/edit/shell were correctly confined to the project while
    /init scaffolded documentation into the HARNESS -- one session with two
    ideas of where the work was.

    ASSERTED AT main(), because that is where the decision now lives and
    because everything else follows from it: config_loader.get_project_path()
    is the single resolver for /init's destination (both in
    project_init.generator and, decisively, in write_project_doc's own
    _project_root), for D17 trust, for the `.venastine/` tier and for
    UserMemory's project scope. Nothing in test_project_init.py could see
    this -- its `project` fixture calls config_loader.initialize() itself
    and never touches the environment.
    """

    def _resolved(self, monkeypatch):
        """The project path main() actually computed."""
        import main

        seen = {}

        def _record(path, *a, **k):
            seen["path"] = path
            return {}

        monkeypatch.setattr(main, "load_project_config", _record)
        main.main([])
        return seen["path"]

    def test_a_named_workspace_is_the_project(self, startup, monkeypatch,
                                              tmp_path):
        import config

        workspace = tmp_path / "some-project"
        workspace.mkdir()
        monkeypatch.setattr(config, "WORKSPACE_DIR", str(workspace))
        monkeypatch.setattr(config, "WORKSPACE_DIR_EXPLICIT", True)

        assert self._resolved(monkeypatch) == os.path.realpath(str(workspace))

    def test_without_one_the_project_is_still_the_working_directory(
            self, startup, monkeypatch, tmp_path):
        """The population this must not disturb. AGENT_WORKSPACE defaults
        to ./workspace, a SUBDIRECTORY of wherever you launched -- so the
        rule is the presence of the variable, never its value, or everyone
        who set nothing would find their project moved one level down."""
        import config

        monkeypatch.setattr(config, "WORKSPACE_DIR", "./workspace")
        monkeypatch.setattr(config, "WORKSPACE_DIR_EXPLICIT", False)

        assert self._resolved(monkeypatch) == os.getcwd()

    def test_the_workspace_guard_still_runs_first(self, startup, monkeypatch,
                                                  tmp_path):
        """What makes the reversal safe, and it is an ordering that already
        existed: check_workspace() refuses a workspace that is or sits
        inside the harness install tree, several lines above this. So the
        project can never become the harness by this route -- which is a
        second reason the npm launcher must never set the variable."""
        import config
        import main

        monkeypatch.setattr(config, "WORKSPACE_DIR", str(tmp_path))
        monkeypatch.setattr(config, "WORKSPACE_DIR_EXPLICIT", True)
        monkeypatch.setattr(main.protected_paths, "check_workspace",
                            lambda _path: "refused for the test")

        seen = {}
        monkeypatch.setattr(main, "load_project_config",
                            lambda path, *a, **k: seen.setdefault("path", path))

        assert main.main([]) == 2
        assert "path" not in seen, (
            "the project path was resolved from a workspace the guard had "
            "already refused")


class TestStartupDoesNoWorkBeforeArgparse:
    """Audit #101. `--help` created a 77 KB six-table SQLite database and
    a log directory in whatever directory it was run from, for output
    that touches no data at all."""

    def test_help_creates_nothing(self, startup, capsys):
        import main

        with pytest.raises(SystemExit) as exit_info:
            main.main(["--help"])
        assert exit_info.value.code == 0
        assert startup == [], f"--help did {startup}"

    def test_a_typod_flag_creates_nothing(self, startup):
        import main

        with pytest.raises(SystemExit) as exit_info:
            main.main(["--notaflag"])
        assert exit_info.value.code == 2
        assert startup == []

    def test_a_real_run_still_gets_its_schema(self, startup):
        """The control. #101's own text says --memories/--summary/--init
        need no schema; all three do -- --memories reads usermemory,
        --summary reads threadsummary, and --init runs a model turn that
        logs messages. So this must not become "create it lazily"."""
        import main

        main.main([])
        assert "create_db" in startup
        assert startup.index("create_db") < startup.index("run_chat")

    def test_project_config_without_init_is_refused_not_ignored(
            self, startup, capsys):
        """§24 I17. `--software-project` and `--research-project` are
        silently ignored without `--init`, and this one deliberately is
        not: someone who types `--project-config` on its own and gets an
        ordinary chat session has been told nothing about why their
        project still has no settings.json.

        The older two keep their silence -- changing them is a behaviour
        change with users, and this flag has none yet.
        """
        import main

        assert main.main(["--project-config"]) == 1
        assert "init" not in startup and "run_chat" not in startup
        assert "--init" in capsys.readouterr().out

    def test_the_early_exits_skip_the_legacy_sweep(self, startup):
        """N6. The sweep exists to keep the THREAD PICKER uncluttered and
        none of these shows one, while #82 measured it at 441ms on a
        2000x2000 database -- per launch."""
        import main

        assert main.main(["--memories"]) == 0
        assert "sweep" not in startup, startup

    def test_a_session_still_gets_the_sweep(self, startup):
        """The control for the one above: moving it must not delete it."""
        import main

        main.main([])
        assert "sweep" in startup
        assert startup.index("create_db") < startup.index("sweep"), (
            "the sweep reads the column create_db_and_tables ensures")

    def test_mcp_is_torn_down_even_when_the_run_raises(self, startup,
                                                       monkeypatch):
        """`finally`, not "at the end": run_research raises SystemExit(1)
        on a failed pipeline and Ctrl+C arrives as KeyboardInterrupt.
        Both are ordinary exits that must still reap child processes."""
        import main

        def _boom(*a, **k):
            startup.append("run_chat")
            raise KeyboardInterrupt

        monkeypatch.setattr(main, "run_chat", _boom)
        with pytest.raises(KeyboardInterrupt):
            main.main([])
        assert startup[-1] == "teardown_mcp"


class TestTheModeValidations:
    """Four parser.error calls, each carrying a comment about a real bug
    it fixed, and none of them reachable by a test until N7."""

    @staticmethod
    def _refuses(argv, needle):
        import main

        with pytest.raises(SystemExit) as exit_info:
            main.main(argv)
        assert exit_info.value.code == 2
        return needle

    def test_tui_with_research_mode(self, startup, capsys):
        self._refuses(["--tui", "--mode", "research"], "")
        assert "use /research inside the TUI" in capsys.readouterr().err

    def test_research_without_a_query(self, startup, capsys):
        self._refuses(["--mode", "research"], "")
        assert "requires a positional query" in capsys.readouterr().err

    def test_tui_with_a_positional_query(self, startup, capsys):
        self._refuses(["--tui", "hello"], "")
        assert "does not take a positional query" in capsys.readouterr().err

    @pytest.mark.parametrize("flag", ["--attended", "--unattended",
                                      "--review", "--no-review", "--scout"])
    def test_research_only_flags_are_refused_in_chat(self, flag, startup,
                                                     capsys):
        """N8, audit #141. --review and --no-review are documented exactly
        like their three siblings -- --help renders both as "Research
        mode: ..." -- and were not in the guard, so resolve_review()
        computed a value run_chat has no parameter for and nothing was
        said. Both spellings, because refusing one and tolerating the
        other makes the guard a special case rather than a rule."""
        self._refuses([flag, "hello"], "")
        assert "apply to --mode research" in capsys.readouterr().err

    def test_attended_and_unattended_together_are_refused(self, startup,
                                                          capsys):
        """ROADMAP_v3 §113. One asks about every gated call and the other
        asks nothing, so the pair is a contradiction, refused at parse
        time rather than resolved by a precedence nobody can see."""
        self._refuses(["--mode", "research", "--attended",
                       "--unattended", "q"], "")
        assert "choose one" in capsys.readouterr().err

    def test_scout_and_resume_together_are_refused(self, startup, capsys):
        """ROADMAP_v3 §113 (WT2). A scout is a new run's mode; a resumed
        run goes on in the mode it was started in, and a scout's resume is
        the rest of the run."""
        self._refuses(["--mode", "research", "--scout", "--resume",
                       "5fc55fac"], "")
        assert "--scout starts a new run" in capsys.readouterr().err

    def test_a_scout_launch_hands_it_on(self, startup, monkeypatch):
        import main
        seen = {}
        monkeypatch.setattr(main, "run_research",
                            lambda *a, **k: seen.update(k))
        assert main.main(["--mode", "research", "--scout", "q"]) == 0
        assert seen["scout"] is True
        assert main.main(["--mode", "research", "q"]) == 0
        assert seen["scout"] is False

    def test_an_unattended_launch_hands_on_nothing_that_asks(self, startup,
                                                             monkeypatch):
        """ROADMAP_v3 §113 (WT6). No sources channel, no review consent, and
        no attended approvals even where settings.json asks for them; a
        launch without the flag gets all three."""
        import main
        seen = {}
        monkeypatch.setattr(main, "run_research",
                            lambda *a, **k: seen.update(k))
        monkeypatch.setattr(main, "build_sources_channel", lambda: "SOURCES")
        monkeypatch.setattr(main, "build_review_consent", lambda: "CONSENT")
        monkeypatch.setattr(main, "build_research_authorization",
                            lambda spec, attended: ("AUTH", attended))
        monkeypatch.setattr(main, "load_project_config", lambda *a, **k: {
            "research": {"approval_mode": "attended"}})

        assert main.main(["--mode", "research", "--review", "--unattended",
                          "q"]) == 0
        assert (seen["ask"], seen["review"], seen["unattended"],
                seen["authorization"]) == (None, None, True, ("AUTH", False))
        assert main.main(["--mode", "research", "--review", "q"]) == 0
        assert (seen["ask"], seen["review"], seen["unattended"],
                seen["authorization"]) == ("SOURCES", "CONSENT", False,
                                           ("AUTH", True))

    def test_they_are_accepted_in_research_mode(self, startup):
        """The control: a guard that refused them everywhere would pass
        the test above and break the flag."""
        import main

        assert main.main(["--mode", "research", "--review", "q"]) == 0
        assert "run_research" in startup


# ===========================================================================
# ---- ROADMAP_v3 §101: what a --tui launch does with every flag ------------
# ===========================================================================

#: Every option string `main.build_parser()` accepts, and what a `--tui`
#: launch does with it. ONE answer each, and LF3 is the reason the
#: table exists at all: before §101, `--effort`, `--thread` and `--ref` were
#: read, validated and dropped on this path without a word, while main.py
#: already refused `--tui` with a query because "silently dropped" is not
#: honest. A new flag fails `test_every_flag_has_exactly_one_answer` until
#: it is placed here -- which is the moment to decide what the TUI does
#: with it.
#:
#: REACHES THE TUI -- handed to tui.app.run, as the keyword named.
_TUI_TAKES = {
    "--provider": "cli_pinned",
    "--model": "cli_pinned",
    "--effort": "effort",
    "--thread": "thread_id",
    "--ref": "refs",
    # ROADMAP_v4 §178 (GI2): opens the TUI, with the installer over it.
    "--setup": "setup",
}
#: USED BEFORE THE BRANCH -- read by the startup both shells share.
_USED_BEFORE = {
    "--tui": "the branch itself",
    "--trust-project": "load_project_config's trust answer",
    # ROADMAP_v3 §141 (CP3): written into config.yaml before the posture is
    # read, so both shells run on it.
    "--preset": "_stage_preset, above posture.apply_cli",
    # ROADMAP_v3 §149 (ST10): the target SSH commands go to for this launch,
    # picked below the posture, so both shells send them there.
    "--ssh-target": "ssh_targets.pick_for_launch, below posture.apply_cli",
    "--version": "argparse action='version', before main()",
}
#: REFUSED -- parser.error before anything connects. Each with an argv
#: that reaches the refusal.
_REFUSED = {
    "query": ["hello"],
    "--mode": ["--mode", "research"],
    "--grant": ["--grant"],
    "--grant-tools": ["--grant-tools", "shell"],
    "--attended": ["--attended"],
    # ROADMAP_v3 §113. Research mode's, like --attended beside it.
    "--unattended": ["--unattended"],
    "--scout": ["--scout"],
    "--review": ["--review"],
    "--no-review": ["--no-review"],
    # Bare: it lists stored runs. A value would have to survive the
    # parser's own type check first, and a refusal THERE would pass this
    # table for a reason that is not main()'s.
    "--resume": ["--resume"],
    "--compare-runs": ["--compare-runs", "aaaa", "bbbb"],
    "--research-settings": ["--research-settings", "aaaa"],
    # ROADMAP_v3 §115 (ME2). Named runs, so the argv is not mistaken for
    # the bare spelling that reads every completed run.
    "--sweep-constants": ["--sweep-constants", "aaaa"],
    # ROADMAP_v3 §116 (QA2). It takes no run id: the table is every run.
    "--model-table": ["--model-table"],
    # ROADMAP_v3 §115 (ME3): refused naming /research --study, and
    # --held-out and --sample because each goes with --study alone.
    "--study": ["--study", "status", "cases.yaml"],
    "--held-out": ["--held-out"],
    "--sample": ["--sample", "2"],
    "--same-config": ["--same-config"],
    "--allow-embedding": ["--allow-embedding"],
    "--min-similarity": ["--min-similarity", "0.9"],
    # The benchmark runner's: chat mode's counts, which /usage shows in
    # the TUI.
    "--usage-json": ["--usage-json", "usage.json"],
}
#: A DATA COMMAND, REFUSED BEFORE ANYTHING RUNS (LF5). Without --tui each
#: runs instead of a shell; under --tui it used to run too, leaving --tui
#: unused without a word, and now parser.error names the slash command
#: straight after parse_args. `--project-config` is a refusal of its own
#: without --tui (it belongs to --init), and under --tui is refused as the
#: /init option it is. Each with an argv, the spelling its refusal names,
#: and what `startup` records when it runs without --tui (None: it prints
#: its own refusal and returns 1).
_DATA_COMMANDS = {
    "--memories": (["--memories"], "use /memories inside", "memories"),
    "--forget": (["--forget", "x"], "use /forget inside", "memories"),
    "--summary": (["--summary"], "and use /summary", "summary"),
    "--secrets": (["--secrets", "status"], "use /secrets inside", "secrets"),
    "--ssh": (["--ssh", "list"], "use /ssh inside", "ssh"),
    "--doctor": (["--doctor"], "use /doctor inside", "doctor"),
    "--init": (["--init"], "use /init inside", "init"),
    # ROADMAP_v4 §178 (GI19).
    "--set": (["--set", "max_steps=9"], "use /config inside", "set"),
    "--project-config": (["--project-config"], "use /init --config inside",
                         None),
}
#: MODIFIES --init -- read inside run_init_command only, so without --init
#: it is ignored in EVERY shell, deliberately: §24 I17 refused
#: `--project-config` on its own and kept these two silent, "a behaviour
#: change with users" (test_project_config_without_init_is_refused_not_ignored).
_INIT_ONLY = {"--software-project", "--research-project"}


@pytest.fixture
def tui_launch(startup, monkeypatch):
    """`startup`, plus the TUI branch's own two calls stubbed: the app
    (whatever it was handed is recorded) and the terminal handover, which
    reaches the real console."""
    import main
    import tui.app

    handed = []

    def _run(*args, **kwargs):
        startup.append("run_tui")
        handed.append(kwargs)

    monkeypatch.setattr(tui.app, "run", _run)
    monkeypatch.setattr(main, "_release_terminal", lambda: True)
    monkeypatch.setattr(main, "run_secrets_command",
                        lambda *a, **k: startup.append("secrets") or 0)
    monkeypatch.setattr(main, "run_ssh_command",
                        lambda *a, **k: startup.append("ssh") or 0)
    monkeypatch.setattr(main, "run_set_command",
                        lambda *a, **k: startup.append("set") or 0)
    return handed


class TestEveryFlagReachesTheTuiOrIsRefused:
    """ROADMAP_v3 §101 (LF1-LF3, LF5)."""

    def test_every_flag_has_exactly_one_answer(self):
        """The census. Read from the parser itself, so a flag added to
        build_parser and to nothing here fails by name."""
        import main

        accepted = set()
        for action in main.build_parser()._actions:
            if action.dest == "help":
                continue
            accepted.update(action.option_strings or [action.dest])
        tables = (set(_TUI_TAKES), set(_USED_BEFORE), set(_REFUSED),
                  set(_DATA_COMMANDS), _INIT_ONLY)
        placed = [name for table in tables for name in table]
        assert len(placed) == len(set(placed)), \
            "a flag has two answers; it can have only one"
        assert accepted - set(placed) == set(), (
            f"no answer for {sorted(accepted - set(placed))} under --tui: "
            f"make tui.app.run take it, or refuse it with --tui in main()")
        assert set(placed) - accepted == set(), \
            f"answers for flags the parser no longer has: {sorted(set(placed) - accepted)}"

    @pytest.mark.parametrize("flag", sorted(_REFUSED))
    def test_a_refused_flag_is_refused_before_anything_connects(
            self, flag, startup, tui_launch):
        import main

        with pytest.raises(SystemExit) as exit_info:
            main.main(["--tui", *_REFUSED[flag]])
        assert exit_info.value.code == 2
        assert "setup_mcp" not in startup and "run_tui" not in startup

    @pytest.mark.parametrize("flag", sorted(_DATA_COMMANDS))
    def test_a_data_command_is_refused_before_anything_runs(
            self, flag, startup, tui_launch, capsys):
        """LF5. Before batch 278 the command ran and --tui did nothing.
        `startup` empty is the strong half: no log directory, no database,
        no project config read, the command itself not run, no shell."""
        import main

        argv, spelling, _ = _DATA_COMMANDS[flag]
        with pytest.raises(SystemExit) as exit_info:
            main.main(["--tui", *argv])
        assert exit_info.value.code == 2
        assert startup == []
        err = capsys.readouterr().err
        assert f"--tui does not take {flag};" in err
        assert spelling in err

    @pytest.mark.parametrize("flag", sorted(_DATA_COMMANDS))
    def test_without_tui_a_data_command_still_runs_instead_of_a_shell(
            self, flag, startup, tui_launch, capsys):
        """The control: LF5 refuses the combination, not the command."""
        import main

        argv, _, ran = _DATA_COMMANDS[flag]
        code = main.main(argv)
        assert "run_tui" not in startup and "run_chat" not in startup
        if ran is None:
            assert code == 1
            assert "--project-config is part of --init" in capsys.readouterr().out
        else:
            assert code == 0
            assert ran in startup

    @pytest.mark.parametrize("argv, spelling", [
        (["--init", "--software-project"],
         "--tui does not take --init; use /init --software inside the TUI."),
        (["--init", "--research-project", "--project-config"],
         "--tui does not take --init; use /init --research --config inside"),
        (["--init", "--software-project", "--research-project"],
         "use /init [--software|--research] inside"),
        (["--project-config", "--software-project"],
         "--tui does not take --project-config; use /init --software --config"),
    ])
    def test_an_init_refusal_spells_init_s_own_options(
            self, argv, spelling, startup, tui_launch, capsys):
        """The kind flags are /init's options under longer names; both at
        once is offered as the choice, since /init refuses the pair."""
        import main

        with pytest.raises(SystemExit):
            main.main(["--tui", *argv])
        assert spelling in capsys.readouterr().err

    @pytest.mark.parametrize("argv, named", [
        (["--summary", "--memories"], "--memories"),
        (["--init", "--secrets", "status"], "--secrets"),
    ])
    def test_the_flag_named_is_the_one_that_would_have_run(
            self, argv, named, startup, tui_launch, capsys):
        import main

        with pytest.raises(SystemExit):
            main.main(["--tui", *argv])
        assert f"--tui does not take {named};" in capsys.readouterr().err

    @pytest.mark.parametrize("flag", sorted(_INIT_ONLY))
    def test_a_kind_flag_without_init_still_starts_the_tui(
            self, flag, startup, tui_launch):
        """The other control: §24 I17 keeps these silent without --init in
        every shell, and LF5 refuses only what would have run instead."""
        import main

        main.main(["--tui", flag])
        assert "run_tui" in startup

    def test_effort_reaches_the_tui_pinned(self, startup, tui_launch):
        """LF1. Before §101 the sidebar read the shipped `high` whatever
        --effort said."""
        import main

        main.main(["--tui", "--effort", "low"])
        assert tui_launch[-1]["effort"] == "low"
        assert tui_launch[-1]["effort_pinned"] is True

    def test_effort_auto_reaches_the_tui_as_off(self, startup, tui_launch):
        """`auto` is the explicit off switch in both shells, resolved once
        by resolve_effort -- not a level the TUI would send."""
        import main

        main.main(["--tui", "--effort", "auto"])
        assert tui_launch[-1]["effort"] is None
        assert tui_launch[-1]["effort_pinned"] is True

    def test_no_effort_flag_pins_nothing(self, startup, tui_launch):
        """The control: without the flag tui.effort keeps winning inside
        the TUI (batch 25), so nothing may claim a flag named it."""
        import main

        main.main(["--tui"])
        assert tui_launch[-1]["effort_pinned"] is False

    def test_thread_reaches_the_tui(self, startup, tui_launch):
        """LF2. relaunch_argv writes --thread for a /config restart, and the
        relaunched TUI then ignored the flag its own restart had written."""
        import main

        thread = uuid4()
        main.main(["--tui", "--thread", str(thread)])
        assert tui_launch[-1]["thread_id"] == thread

    def test_refs_reach_the_tui(self, startup, tui_launch):
        import main

        main.main(["--tui", "--ref", "a", "--ref", "b"])
        assert tui_launch[-1]["refs"] == ["a", "b"]

    def test_the_pair_still_pins(self, startup, tui_launch):
        """§43 RM3's flag, unchanged by §101 -- the census lists it as
        reaching the TUI, so it is held here with the three new ones."""
        import main

        main.main(["--tui"])
        assert tui_launch[-1]["cli_pinned"] is False
        main.main(["--tui", "--model", "m"])
        assert tui_launch[-1]["cli_pinned"] is True

    def test_trust_project_is_read_before_the_branch(self, startup,
                                                     tui_launch, monkeypatch):
        import main

        answers = []
        monkeypatch.setattr(main, "load_project_config",
                            lambda path, trust: answers.append(trust) or {})
        main.main(["--tui", "--trust-project"])
        assert answers == [True] and "run_tui" in startup


# ===========================================================================
# ---- Audit #102: the fail-safes and call sites nothing pinned -------------
# ===========================================================================

class TestThePresetFlag:
    """ROADMAP_v3 §141 (CP3, CP9). `--preset` writes config.yaml, this
    launch runs on what it wrote, and nothing reads the posture first.

    Driven through `main.main` with the `startup` stubs, on a copy of
    config.yaml: every value the flag rebinds on `config`, the schema's
    cache, the two rebuilt tables and the posture are registered with
    monkeypatch first, so the next test gets them back.
    """

    @pytest.fixture
    def copy(self, startup, tmp_path_factory, monkeypatch):
        import shutil

        import config
        import config_edit
        import config_schema
        from security import posture

        target = tmp_path_factory.mktemp("install") / "config.yaml"
        shutil.copyfile(config_schema.CONFIG_PATH, target)
        monkeypatch.setattr(config_schema, "CONFIG_PATH", str(target))
        for key in (config_schema.PRESET_KEY, *config_schema.PRESET_SCALARS):
            for name in config_schema.constant_names(key):
                monkeypatch.setattr(config, name, getattr(config, name))
        for name in ("ToolPermissions", "ToolApprovals"):
            monkeypatch.setattr(config, name, getattr(config, name))
            monkeypatch.setattr(config_schema, name,
                                getattr(config_schema, name))
        monkeypatch.setattr(config_schema, "_cached", config_schema._cached)
        monkeypatch.setattr(posture, "_posture", posture._posture)
        config_edit.forget_document()
        return target

    def test_hardened_is_written_and_this_launch_runs_on_it(
            self, copy, startup, capsys):
        import config
        import config_schema
        import main
        from security import posture

        assert main.main(["--preset", "hardened"]) == 0
        assert "run_chat" in startup
        written = config_schema.load(path=str(copy))
        assert config_schema.preset_state(written) == \
            config_schema.PresetState(base="hardened")
        current = posture.current()
        assert current.shell_approval_mode == "always"
        assert current.container_hardening.run_as_user is True
        assert current.disk_bounds.max_file_mb == 1024
        assert config.ToolPermissions().write is False
        assert config.PRESET == "hardened"
        assert "[preset] hardened: every shell command asks" in \
            capsys.readouterr().out

    def test_permissive_turns_the_tools_on_for_this_launch(
            self, copy, startup):
        import config
        import main
        from security import permissions

        assert main.main(["--preset", "permissive"]) == 0
        assert config.ToolPermissions().shell is True
        assert permissions.is_tool_allowed("write")

    def test_an_install_that_cannot_be_written_starts_nothing(
            self, copy, startup, monkeypatch, capsys):
        import config_edit
        import main

        before_file = copy.read_bytes()

        def _refuse(_proposal):
            raise PermissionError("read-only install")

        monkeypatch.setattr(config_edit, "commit", _refuse)
        assert main.main(["--preset", "hardened"]) == 2
        assert "run_chat" not in startup and "setup_mcp" not in startup
        assert copy.read_bytes() == before_file
        assert ("--preset hardened could not be written to config.yaml "
                "(read-only install). Nothing was changed, and nothing was "
                "started.") in capsys.readouterr().err

    def test_a_reader_above_the_fold_in_fails_the_launch_loudly(
            self, copy, startup):
        """The UN2 guard, live: something that read the posture before the
        preset was folded in acted on the values from before it."""
        import main
        from security import posture

        posture.current()
        with pytest.raises(RuntimeError, match="already been read"):
            main.main(["--preset", "hardened"])

    def test_without_the_flag_nothing_is_written(self, copy, startup):
        import main

        before = copy.read_bytes()
        assert main.main([]) == 0
        assert copy.read_bytes() == before

    def test_a_refused_command_line_writes_nothing(self, copy, startup):
        """The write is below every parser.error."""
        import main

        before = copy.read_bytes()
        with pytest.raises(SystemExit):
            main.main(["--preset", "hardened", "--same-config"])
        assert copy.read_bytes() == before

    @pytest.mark.parametrize("argv", [
        ["--attended"], ["--tui", "a question"], ["--tui", "--mode", "research"],
        ["--mode", "research"], ["--resume", "aaaa", "a question"],
        ["--mode", "research", "q", "--attended", "--unattended"]],
        ids=" ".join)
    def test_nor_does_a_mode_the_launch_refuses(self, copy, startup, argv):
        """These were asked below the write, the trust prompt and the
        database, so each changed something before it was refused."""
        import main

        before = copy.read_bytes()
        with pytest.raises(SystemExit) as refused:
            main.main(["--preset", "permissive", *argv])
        assert refused.value.code == 2
        assert copy.read_bytes() == before
        assert startup == []

    @pytest.mark.parametrize("check", ["check_workspace", "check_project"])
    def test_nor_does_a_launch_a_folder_check_refuses(
            self, copy, startup, monkeypatch, check):
        """The check still runs under the preset's posture: it is worked out
        above it, and written below it."""
        import main
        from security import posture, protected_paths

        seen = []

        def _refuse(_path):
            seen.append(posture.current().shell_approval_mode)
            return "not here"

        monkeypatch.setattr(protected_paths, check, _refuse)
        before = copy.read_bytes()
        assert main.main(["--preset", "hardened"]) == 2
        assert copy.read_bytes() == before
        assert seen == ["always"] and startup == ["configure_logging"]


class TestTheDecliningDefaults:
    """25 mutations against main.py left seven survivors. These are the
    four that decide whether something happens when NOBODY ANSWERED --
    the declining defaults the whole interaction design rests on, at the
    one place a CLI user authorises tool execution.

    The contrast is inside the same file: _prompt_review_decision's
    identical rule IS pinned. §20's consent path got a test for its
    timeout; §25's approval path, which governs whether a tool runs at
    all, did not.
    """

    @staticmethod
    def _ask(kind, payload, typed=None):
        import unittest.mock as mock

        import main
        from core import interaction
        from tests.conftest import FakeStdinReader

        reader = FakeStdinReader([typed] if typed is not None else [])
        with mock.patch.object(main, "_stdin_reader", return_value=reader):
            channel = main.build_attended_provider()
        return interaction.ask(
            channel, interaction.Request(kind=kind, payload=payload))

    def test_an_unanswered_approval_denies(self):
        """Mutation: `if answer is None: return True`. Green on the whole
        suite before this -- an unanswered approval prompt would RUN the
        tool."""
        from core import interaction

        assert self._ask(interaction.APPROVAL, _PAYLOADS["approval"]) is False

    def test_an_approval_is_granted_when_answered(self):
        """The control. A test for the line above passes just as well
        against a gate that denies everything."""
        from core import interaction

        assert self._ask(interaction.APPROVAL, _PAYLOADS["approval"],
                         typed="y") is True

    def test_a_blank_signoff_refuses_the_spawn(self):
        """Mutation: `if not cleaned: return set()`. Green before this --
        a blank sign-off would SPAWN the subagent with nothing granted
        instead of refusing it. None and set() are different answers:
        set() spawns, which is a legitimate choice a user can make, and
        nobody made it."""
        from core import interaction

        assert self._ask(interaction.SUBAGENT_SIGNOFF,
                         _PAYLOADS["subagent_signoff"], typed="") is None

    def test_an_unanswered_signoff_refuses_the_spawn(self):
        from core import interaction

        assert self._ask(interaction.SUBAGENT_SIGNOFF,
                         _PAYLOADS["subagent_signoff"]) is None

    def test_none_grants_nothing_but_still_spawns(self):
        """The control for the pair above, and the reason SAFE_DEFAULTS
        distinguishes them at all."""
        from core import interaction

        assert self._ask(interaction.SUBAGENT_SIGNOFF,
                         _PAYLOADS["subagent_signoff"],
                         typed="none") == set()


    def test_a_line_naming_nothing_refuses_the_spawn(self):
        """S16-01. `xyz` fell out of the piece loop with an empty
        `chosen`, and the function returned it -- but the empty set is
        already taken: it is the explicit `none`, and `core/loop.py:440`
        spawns on "not None". So a mistyped refusal became an
        authorisation to spawn. Measured through the real channel before
        the fix: `xyz` returned set() and SPAWNED.

        The pair either side of this were pinned (blank and unanswered)
        and no test typed a non-blank line that named nothing, which is
        why a hole between two green cells stayed green.
        """
        from core import interaction

        assert self._ask(interaction.SUBAGENT_SIGNOFF,
                         _PAYLOADS["subagent_signoff"], typed="xyz") is None

    def test_a_line_of_numbers_that_name_nothing_refuses_too(self):
        """The same hole reached with input that LOOKS like the thing the
        prompt asked for. `0 99` is two digits, both out of range, so
        every piece is dropped by the bounds check rather than by the
        isdigit check -- a different route to the same empty set, and the
        one a user hits by miscounting rather than by mistyping.
        """
        from core import interaction

        assert self._ask(interaction.SUBAGENT_SIGNOFF,
                         _PAYLOADS["subagent_signoff"], typed="0 99") is None

    def test_a_mixed_line_still_grants_what_it_named(self):
        """THE CONTROL FOR THE TWO ABOVE, and the reason the fix is "no
        valid piece" rather than "any invalid piece". `1 xyz` named one
        candidate and misspelled something else; refusing the spawn over
        the second half would discard an answer the user did give, and
        the per-piece message already says what was ignored.
        """
        from core import interaction

        assert self._ask(interaction.SUBAGENT_SIGNOFF,
                         _PAYLOADS["subagent_signoff"],
                         typed="1 xyz") == {"remember"}

    def test_the_refusal_says_which_kind_of_refusal_it_was(self, capsys):
        """Not decoration: a user who typed a tool name instead of its
        number gets a refused spawn, and "nothing there named a tool" is
        the difference between a bug and an answer they can correct. The
        blank case says "no answer"; this one cannot, because there was
        one.
        """
        from core import interaction

        self._ask(interaction.SUBAGENT_SIGNOFF,
                  _PAYLOADS["subagent_signoff"], typed="remember")
        out = capsys.readouterr().out
        assert "nothing there named a tool" in out, out
        assert "the spawn was refused" in out, out


class TestAPipeDoesNotAcknowledgeAnMcpServer:
    """#102's fourth survivor. Mutation: drop the non-tty
    `approved.pop(...)`, and a piped run CONNECTS an unacknowledged
    user-level MCP server. D31's skip is the branch that exists so the
    prompt can legitimately be absent -- #60 is about what the prompt
    says, this is about the run that never sees one."""

    @staticmethod
    def _pending(monkeypatch, interactive):
        import main
        from mcp_client import config as mcp_config

        cfg = mcp_config.ServerConfig(
            name="srv", tier="user", path="<test>", transport="stdio",
            command="unused")
        monkeypatch.setattr(mcp_config, "is_known", lambda c: False)
        monkeypatch.setattr(main.sys.stdin, "isatty", lambda: interactive)
        return main._confirm_user_level_servers({"srv": cfg})

    def test_a_pipe_skips_it(self, monkeypatch, capsys):
        assert self._pending(monkeypatch, interactive=False) == {}
        assert "not an interactive session" in capsys.readouterr().err

    def test_a_terminal_can_still_accept_it(self, monkeypatch, cli_stdin):
        """The control: skipping unconditionally would pass the test
        above and make user-level servers unusable."""
        from mcp_client import config as mcp_config

        cli_stdin("y")
        monkeypatch.setattr(mcp_config, "remember_server", lambda c: None)
        assert set(self._pending(monkeypatch, interactive=True)) == {"srv"}

    def test_a_terminal_can_decline_it(self, monkeypatch, cli_stdin):

        cli_stdin("n")
        assert self._pending(monkeypatch, interactive=True) == {}


class TestResumingAThreadReplaysItAtTheCallSite:
    """#102: deleting `_print_replay(current_thread_id)` from run_chat
    left all 1406 green, because the test named for the behaviour called
    the RENDERER directly and --thread was never exercised.

    tests/BREAKING_CHANGES.md already records this lesson, from §21b:
    "a helper existing proves nothing if nobody calls it". Same
    repository, one section later, in the file the rule is about.
    """

    def test_run_chat_replays_a_resumed_thread(self, mocker, capsys,
                                               fake_storage, cli_stdin):
        import main

        mocker.patch.object(
            main, "replay_entries",
            return_value=[("user", "earlier question", (), ""),
                          ("assistant", "earlier answer", (), "")])
        cli_stdin()                      # EOF immediately: no turn needed
        main.run_chat(uuid4(), "ANTHROPIC", "m")

        out = capsys.readouterr().out
        assert "earlier question" in out
        assert "end of 2 replayed entries" in out

    def test_a_new_thread_replays_nothing(self, mocker, capsys,
                                          fake_storage, cli_stdin):
        """The control: calling it unconditionally would print
        "(this thread has no messages yet)" at the top of every fresh
        session."""
        import main

        replay = mocker.patch.object(main, "replay_entries", return_value=[])
        cli_stdin()
        main.run_chat(None, "ANTHROPIC", "m")
        assert not replay.called


class TestRunResearchRefusesAnIncompleteStream:
    """#102: dropping the `if run is None` guard left the suite green.
    Its comment names the contract it matches -- run_pipeline_to_completion
    raises RuntimeError on the same condition -- and says carrying on
    "would fail later on a None run instead"."""

    def test_a_stream_with_no_run_complete_is_an_error(self, mocker, capsys):
        import main

        mocker.patch(
            "core.reasoning.orchestrator.stream_deep_research_pipeline",
            return_value=iter([]))

        with pytest.raises(SystemExit) as exit_info:
            main.run_research("q", "ANTHROPIC", "m")

        assert exit_info.value.code == 1
        assert "without yielding a run_complete" in capsys.readouterr().out


class TestCtrlDAtAStartupPrompt:
    """#102: `_ask` catching KeyboardInterrupt instead of EOFError left
    the suite green. Its docstring names the bug it fixed -- "Ctrl+D at a
    startup prompt raised EOFError out of a bare input(), giving a
    traceback where the default-No path was wanted"."""

    def test_eof_is_an_empty_answer(self, cli_stdin):
        import main

        cli_stdin()                      # nothing typed: straight to EOF
        assert main._ask("Connect to it? [y/N]: ") == ""

    def test_a_typed_line_still_comes_back(self, cli_stdin):
        """The control: returning "" unconditionally would pass the test
        above and make every startup prompt unanswerable."""
        import main

        cli_stdin("y")
        assert main._ask("Connect to it? [y/N]: ") == "y"


# ===========================================================================
# ---- #138: launch says what /model says ------------------------------------
# ===========================================================================

class TestTheLaunchProviderCheck:
    """Both shells used to print "Provider: ANTHROPIC" and discover at the
    FIRST MODEL CALL that no providers.json exists -- in a message naming
    neither the file nor the key (#138). The check runs once, in main(),
    before either shell starts, and says what /model's switch says.

    The `startup` fixture chdirs to an empty tmp_path: a fresh clone's
    actual state for the missing-file legs."""

    def test_a_missing_file_warns_naming_it_before_chat_starts(
            self, startup, capsys):
        import main

        main.main([])

        out = capsys.readouterr().out
        assert "[warning]" in out and "was not found" in out, out
        assert "providers.json.example" in out, (
            "the remedy is the one thing a fresh clone needs spelled out")

    def test_the_pure_data_commands_stay_silent(self, startup, capsys):
        """--memories and --forget run no model call; a provider warning
        there is noise. --summary and --init DO make one, so the gate is
        those two only."""
        import main

        main.main(["--memories"])

        assert "[warning]" not in capsys.readouterr().out

    @pytest.mark.parametrize("argv", [
        ["--resume"],
        ["--init", "--project-config"],
        ["--project-config"],
    ])
    def test_the_other_no_model_commands_do_not_open_the_store(
            self, startup, mocker, argv):
        """#425: these three exit without a model call, so they must not
        unlock the provider store or print provider warnings."""
        import credentials
        import main

        prepare = mocker.patch.object(credentials, "prepare_store",
                                      return_value=[])
        issues = mocker.patch.object(credentials, "provider_startup_issues",
                                     return_value=[])
        mocker.patch.object(main, "run_resume_list", return_value=0)
        mocker.patch.object(main, "run_init_command", return_value=0)

        main.main(argv)

        prepare.assert_not_called()
        issues.assert_not_called()

    @pytest.mark.parametrize("beside", [
        ["--resume"],
        ["--init", "--project-config"],
        ["--project-config"],
    ])
    def test_a_summary_beside_one_of_them_still_opens_the_store(
            self, startup, mocker, beside):
        """`--summary` is the command that runs, and it calls a model: with
        the store left shut it would fail for want of a key that is there."""
        import credentials
        import main

        prepare = mocker.patch.object(credentials, "prepare_store",
                                      return_value=[])
        mocker.patch.object(credentials, "provider_startup_issues",
                            return_value=[])
        summary = mocker.patch.object(main, "run_summary_command",
                                      return_value=0)

        main.main(["--summary", "abc", *beside])

        prepare.assert_called_once()
        summary.assert_called_once()

    def test_a_healthy_install_is_silent(self, startup, capsys):
        """Silence is the healthy case's whole UX: /model does not
        announce anything on success either."""
        import json

        import main

        with open("providers.json", "w", encoding="utf-8") as f:
            json.dump({"ANTHROPIC": {"API_KEY": "sk-test", "API_URL": "",
                                     "is_v1_compatible": False,
                                     "supports_stream_usage": True}}, f)

        main.main([])

        assert "[warning]" not in capsys.readouterr().out

    def test_an_empty_key_warns_like_model_does(self, startup, capsys):
        """/model warns rather than refuses on a missing key -- a local
        OpenAI-compatible endpoint legitimately takes none. Launch makes
        the same call on the same facts."""
        import json

        import main

        with open("providers.json", "w", encoding="utf-8") as f:
            json.dump({"ANTHROPIC": {"API_KEY": "", "API_URL": "",
                                     "is_v1_compatible": False,
                                     "supports_stream_usage": True}}, f)

        main.main([])

        out = capsys.readouterr().out
        assert "has no API_KEY" in out and "local endpoint" in out, out

    def test_the_tui_path_leaves_the_provider_check_to_the_app(
            self, startup, monkeypatch, capsys):
        """Batch 44. main() computes NOTHING here on the TUI path.

        It used to compute the findings and hand them over, which was the
        defect: `provider` is resolve_runtime_defaults' answer and §43's
        remembered /model pair is restored later, inside the app -- so the
        list named the config provider while the banner named the restored
        one. The app computes its own; main() must not carry a stale one,
        and must still print nothing (a pre-mount print vanishes under
        Textual's screen, and TranscriptLogHandler attaches only at mount).
        """
        import inspect
        import json

        import tui.app

        seen = {}
        # `cli_pinned` is accepted and recorded rather than swallowed by a
        # **kwargs: §43 (RM5) makes it main()'s answer to "did a flag name
        # the pair", and a double that hid the argument would let the
        # wiring break with this test still green.
        monkeypatch.setattr(
            tui.app, "run",
            # ROADMAP_v3 §101's four and §109's three provenance kwargs named
            # too, for the same reason; TestEveryFlagReachesTheTuiOrIsRefused
            # asserts their values.
            lambda provider, model, settings, cli_pinned=False,
            startup_notices=None, effort=None, effort_pinned=False,
            thread_id=None, refs=None, provider_origin=None,
            model_origin=None, effort_origin=None:
                seen.update(provider=provider, cli_pinned=cli_pinned,
                            provider_origin=provider_origin,
                            model_origin=model_origin,
                            effort_origin=effort_origin,
                            notices=list(startup_notices or ())))

        with open("providers.json", "w", encoding="utf-8") as f:
            json.dump({"OPENAI": {"API_KEY": "k", "API_URL": "",
                                  "is_v1_compatible": True}}, f)

        import main
        main.main(["--tui"])

        # ANTHROPIC is not in that file, so the OLD code path had a finding
        # to hand over. Nothing is printed and nothing is passed.
        assert "[warning]" not in capsys.readouterr().out
        assert seen["provider"] == "ANTHROPIC"
        assert "startup_warnings" not in inspect.signature(
            tui.app.run).parameters, (
            "the parameter is what let a stale finding travel; removing it "
            "is the fix, so its absence is the assertion")
        # BATCH 121's `startup_notices` IS NOT THAT PARAMETER COMING BACK,
        # and the difference is the whole of batch 44's finding: a provider
        # finding is RECOMPUTABLE, and computing it in main() froze it
        # against the config pair while the app went on to restore a
        # remembered one. These are facts main() established and the app
        # cannot rediscover -- a file it created, a terminal it could not
        # free. So the test for them is that no provider finding is in
        # here, not that the list is empty.
        assert not [line for line in seen["notices"]
                    if "provider" in line.lower() or "API_KEY" in line], (
            "a provider finding travelled again, by another name")
        assert seen["cli_pinned"] is False, (
            "no --provider/--model was given, so nothing pinned this launch")

        main.main(["--tui", "--model", "named-on-the-command-line"])
        assert seen["cli_pinned"] is True, (
            "a --model flag has to reach the app: it is what stops a "
            "remembered pair from outranking the command line")


# ===========================================================================
# ---- Batch 25 (#139): --effort, resolve_effort, and the CLI surface -------
# ===========================================================================

def test_build_parser_effort_flag():
    parser = build_parser()
    args = parser.parse_args(["--effort", "high"])
    assert args.effort == "high"
    # Absent must stay None so resolve_effort can tell "flag absent" from
    # "flag given" -- the same mechanism provider/model rely on.
    assert build_parser().parse_args([]).effort is None


def test_resolve_effort_precedence():
    """--effort > settings.json top-level 'effort' > config.DEFAULT_EFFORT.
    'auto' is the explicit off switch at either layer."""
    import config
    from main import resolve_effort

    def ns(effort):
        return SimpleNamespace(effort=effort)

    # flag beats settings
    assert resolve_effort(ns("low"), {"effort": "high"}) == "low"
    # settings beats the config floor
    assert resolve_effort(ns(None), {"effort": "medium"}) == "medium"
    # nothing set -> the config floor ("high" since batch 25)
    assert resolve_effort(ns(None), {}) == "high"
    assert config.DEFAULT_EFFORT == "high"
    # 'auto' at the flag clears even a settings level
    assert resolve_effort(ns("auto"), {"effort": "high"}) is None
    # 'auto' in settings clears too
    assert resolve_effort(ns(None), {"effort": "auto"}) is None


def test_main_resolves_and_passes_effort_to_run_chat(monkeypatch, tmp_path,
                                                     tmp_path_factory):
    """main() computes the level beside provider/model and hands it to the
    chat loop -- a flag that resolved to nothing would make --effort a
    decorative argument.

    THE CHDIR IS NOT DECORATION (batch 107). This is the only `main.main()`
    call in the suite that does not take the `startup` fixture, whose first
    act is exactly this line -- so it is the only one that ran from the
    repository root, which is the harness's own install tree, which
    `check_project` now refuses. It was green on the author's Windows box
    for a reason worth knowing: that shell had `AGENT_WORKSPACE` set, so
    the project resolved elsewhere and the guard never fired. WSL, with the
    variable unset, failed it immediately. A test whose result depends on
    the developer's environment is the same defect as TECHNICAL_DEBT 27 in
    a different place, so the directory is pinned rather than inherited.
    """
    import main

    monkeypatch.chdir(tmp_path)
    # Batch 121, and for the reason the paragraph above gives about
    # AGENT_WORKSPACE: main() creates the user-level mcp.json when there
    # isn't one, and the `startup` fixture this test deliberately does
    # without is where that redirect otherwise lives. A sibling of the
    # launch folder, for the fixture's reason since ROADMAP_v3 §123.
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))

    captured = {}

    def fake_chat(*args, **kwargs):
        captured["effort"] = kwargs.get("effort", "ABSENT")

    monkeypatch.setattr(main, "create_db_and_tables", lambda: None)
    monkeypatch.setattr(main, "_classify_legacy_threads", lambda *a: None)
    monkeypatch.setattr(main, "load_project_config", lambda *a, **k: {})
    monkeypatch.setattr(main, "setup_mcp",
                        lambda project_path: (None, None, []))
    monkeypatch.setattr(main, "teardown_mcp", lambda *a, **k: None)
    monkeypatch.setattr(main, "run_chat", fake_chat)

    main.main(["--effort", "high"])
    assert captured["effort"] == "high"


def test_run_chat_forwards_effort_to_every_turn(mocker, cli_stdin, capsys):
    """The chat turn carries the resolved level; and the header says what
    is running, because a setting that shapes every answer should be
    visible where the provider and model are. The REAL entry point runs,
    wrapped only to record what it was handed."""
    import main

    original = RunAgentLoop.run_agent_conversation
    captured = []

    def spy(*args, **kwargs):
        captured.append(kwargs.get("effort", "ABSENT"))
        return original(*args, **kwargs)

    mocker.patch.object(
        RunAgentLoop, "_run",
        side_effect=_fake_run_generator(make_model_response(text="ok")))
    mocker.patch.object(RunAgentLoop, "run_agent_conversation",
                        side_effect=spy)

    cli_stdin()
    main.run_chat(None, "ANTHROPIC", "m", first_message="hello",
                  effort="high")

    out = capsys.readouterr().out
    assert "Effort: high" in out, out
    assert captured == ["high"], captured


def test_run_research_forwards_effort_to_the_pipeline(mocker, capsys):
    """#139 on the CLI's other path. The pipeline receives the resolved
    level, and the header names it. run_research imports the generator
    lazily from the orchestrator module, so that is the seam."""
    import main
    from core.reasoning.base import PipelineRun
    from core.reasoning.events import PipelineEvent

    captured = {}
    run = PipelineRun(user_query="q", final_report="REPORT")

    def fake_pipeline(**kw):
        captured.update(kw)
        yield PipelineEvent(kind="run_complete", run=run)

    import core.reasoning.orchestrator as orch
    mocker.patch.object(orch, "stream_deep_research_pipeline",
                        side_effect=fake_pipeline)
    mocker.patch("core.reasoning.output_writer.write_run_artifacts",
                 lambda *a: None)

    main.run_research("q", "ANTHROPIC", "m", effort="high")
    out = capsys.readouterr().out
    assert captured.get("effort") == "high"
    assert "Effort: high" in out


def test_a_plain_run_still_gets_the_floor():
    """A bare `python main.py` now runs at DEFAULT_EFFORT ("high"), not
    silently at None -- resolving nothing must not mean sending nothing,
    or the default change would only ever apply when a flag spoke."""
    import config
    import main

    args = SimpleNamespace(effort=None)
    assert main.resolve_effort(args, {}) == config.DEFAULT_EFFORT == "high"


# ===========================================================================
# ---- ROADMAP_v3 §49 slice 5a (SS59): the masked read ----------------------
# ===========================================================================

class TestTheTerminalActuallyStopsEchoing:
    """`_echo_off` is the only thing that stops a passphrase appearing on
    screen, and every other CLI test replaces the reader wholesale -- so
    nothing had ever run it. That is the defect shape AGENTS.md records for
    `registry.dispatch`: mocking the layer under test removes the thing
    under test.

    Against a REAL pty, because terminal attributes ARE the mechanism and a
    mock of them would assert that the mock works.
    """

    def test_it_clears_the_echo_bit_and_puts_it_back(self):
        import os

        if os.name == "nt":
            pytest.skip("no pty; the Windows branch is covered below")
        termios = pytest.importorskip("termios")
        import main

        controller, follower = os.openpty()
        try:
            before = termios.tcgetattr(follower)
            assert before[3] & termios.ECHO, (
                "a fresh pty should start with echo ON, or this test is "
                "asserting nothing")

            class _Stdin:
                def fileno(self):
                    return follower

                def isatty(self):
                    return True

            original = sys.stdin
            sys.stdin = _Stdin()
            try:
                restore = main._echo_off()
                assert restore is not None
                during = termios.tcgetattr(follower)
                assert not (during[3] & termios.ECHO), (
                    "echo is still on -- a passphrase typed here would be "
                    "drawn on the screen")
                restore()
                after = termios.tcgetattr(follower)
                assert after[3] & termios.ECHO
            finally:
                sys.stdin = original
        finally:
            os.close(controller)
            os.close(follower)

    def test_a_non_tty_reads_nothing_rather_than_echoing_into_a_pipe(self):
        """A redirected stdin has no echo to turn off, so a passphrase
        typed into one lands in the pipe, the scrollback and any log
        capturing the run. None decodes as the declining default, which is
        a refusal the user can see rather than a secret they cannot take
        back."""
        import io

        import main

        reader = main._StdinReader()
        original = sys.stdin
        sys.stdin = io.StringIO("typed anyway\n")
        try:
            assert reader.readline_masked("pass: ") is None
        finally:
            sys.stdin = original

    def test_a_terminal_that_cannot_hide_input_reads_nothing(self,
                                                             monkeypatch):
        """`_echo_off` returning None means this terminal cannot suppress
        the echo. Reading anyway would print it."""
        import main

        monkeypatch.setattr(main, "_echo_off", lambda: None)

        class _Stdin:
            def isatty(self):
                return True

        monkeypatch.setattr(sys, "stdin", _Stdin())
        reader = main._StdinReader()
        monkeypatch.setattr(reader, "_start", lambda: None)
        monkeypatch.setattr(reader, "_ended", lambda: False)
        assert reader.readline_masked("pass: ") is None


class TestUsageJson:
    """`--usage-json`, the benchmark runner's report of a chat run's
    token counts (core/usage_export.py)."""

    def test_the_file_is_written_when_the_chat_run_ends(
            self, startup, monkeypatch, tmp_path):
        import json

        import main
        from cli_commands import ChatSession
        from core import usage_view

        def _run_chat(*args, usage_sink=None, **kwargs):
            startup.append("run_chat")
            session = ChatSession("ANTHROPIC", "m")
            usage_sink.attach(session)
            session.usage.add(usage_view.THREAD, "ANTHROPIC", "m",
                              {"input_tokens": 7, "output_tokens": 3})

        monkeypatch.setattr(main, "run_chat", _run_chat)
        target = tmp_path / "usage.json"
        assert main.main(["--usage-json", str(target), "hello"]) == 0
        data = json.loads(target.read_text(encoding="utf-8"))
        assert data["format"] == "venastine-usage"
        block = data["sources"]["thread"][0]
        assert block["totals"] == {"input_tokens": 7, "output_tokens": 3}
        assert block["calls"] == 1

    def test_a_run_that_raises_still_writes_its_file(
            self, startup, monkeypatch, tmp_path):
        import main

        def _boom(*args, usage_sink=None, **kwargs):
            raise KeyboardInterrupt

        monkeypatch.setattr(main, "run_chat", _boom)
        target = tmp_path / "usage.json"
        with pytest.raises(KeyboardInterrupt):
            main.main(["--usage-json", str(target), "hello"])
        assert target.exists()

    def test_an_existing_file_is_refused_before_anything_runs(
            self, startup, tmp_path):
        import main

        target = tmp_path / "usage.json"
        target.write_text("keep me", encoding="utf-8")
        with pytest.raises(SystemExit) as exit_info:
            main.main(["--usage-json", str(target), "hello"])
        assert exit_info.value.code == 2
        assert "run_chat" not in startup and "setup_mcp" not in startup
        assert target.read_text(encoding="utf-8") == "keep me"

    def test_research_mode_is_refused(self, startup, tmp_path):
        import main

        with pytest.raises(SystemExit) as exit_info:
            main.main(["--mode", "research", "--usage-json",
                       str(tmp_path / "u.json"), "q"])
        assert exit_info.value.code == 2
        assert "run_research" not in startup

    def test_doctor_refuses_it_rather_than_dropping_it(
            self, startup, tmp_path, capsys):
        import main

        with pytest.raises(SystemExit) as exit_info:
            main.main(["--doctor", "--usage-json", str(tmp_path / "u.json")])
        assert exit_info.value.code == 2
        assert "--doctor cannot be combined with --usage-json" in (
            capsys.readouterr().err)
        assert not (tmp_path / "u.json").exists()


class TestCliVersionFlag:
    def test_version_prints_package_version_and_creates_no_files(
            self, tmp_path, monkeypatch, capsys):
        import config_update
        import main

        monkeypatch.setattr(config_update, "LIVE", str(tmp_path / "config.yaml"))
        (tmp_path / "package.json").write_text('{"version": "0.3.99"}', encoding="utf-8")
        with pytest.raises(SystemExit) as excinfo:
            main.build_parser().parse_args(["--version"])
        assert excinfo.value.code == 0
        assert capsys.readouterr().out.strip() == "venastine 0.3.99"
        assert not (tmp_path / "app.db").exists()
        assert not (tmp_path / "logs").exists()

    @pytest.mark.parametrize("contents", ["[]", '{"version": null}'])
    def test_version_falls_back_to_unknown_for_unusable_metadata(
            self, tmp_path, monkeypatch, capsys, contents):
        import config_update
        import main

        monkeypatch.setattr(config_update, "LIVE", str(tmp_path / "config.yaml"))
        (tmp_path / "package.json").write_text(contents, encoding="utf-8")
        with pytest.raises(SystemExit) as excinfo:
            main.build_parser().parse_args(["--version"])
        assert excinfo.value.code == 0
        assert capsys.readouterr().out.strip() == "venastine unknown"

    def test_version_falls_back_to_unknown_without_package_json(
            self, tmp_path, monkeypatch, capsys):
        import config_update
        import main

        monkeypatch.setattr(config_update, "LIVE", str(tmp_path / "config.yaml"))
        with pytest.raises(SystemExit) as excinfo:
            main.build_parser().parse_args(["--version"])
        assert excinfo.value.code == 0
        assert capsys.readouterr().out.strip() == "venastine unknown"
