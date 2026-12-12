"""ROADMAP_v3 §150 (IC1-IC3): NUL is not a terminal.

On Windows the C runtime calls any character device a tty, and NUL is one,
so `python main.py ... < NUL` (and Git Bash's `< /dev/null`, which hands a
native program NUL) read as a terminal to `sys.stdin.isatty()`. Every "is
there someone to ask?" check in `main.py` then printed its question and
read end-of-input as the answer, where a pipe is refused up front with the
check's own "no terminal" words. Measured on Windows 11 (batch 345):

    stdin      isatty()   GetConsoleMode
    console    True       succeeds
    NUL        True       fails (ERROR_INVALID_HANDLE)
    pipe       False      fails
    file       False      fails

`main._stdin_is_terminal` is the one answer now: isatty() on POSIX, and
isatty() plus a console mode on Windows (IC1). A stdin with no descriptor
of its own keeps isatty()'s answer (IC2). Every check in `main.py` asks it,
and the census below fails on a new `sys.stdin.isatty()` anywhere in
production code (IC3).

A test fakes a console or NUL on any platform through `main._is_console`,
the console-mode half: a stand-in stdin whose isatty() is True and which
has a descriptor, with `_is_console` answering True (a console) or False
(NUL). The real device is asked too, where one can be opened in a test:
NUL, a pipe and a file. A console cannot be, and was measured in a console
of its own instead (DEVLOG, batch 345).
"""
import ast
import os
import sys

import pytest

import main
from tests.test_cli import startup  # noqa: F401 -- a fixture, used by name below


class _CharacterDevice:
    """A stdin that isatty() calls a terminal and that has a descriptor:
    a console or NUL, told apart only by `_is_console`. It reads as NUL
    does, end-of-input at once, so a guard that asks anyway gets nothing."""

    def isatty(self):
        return True

    def fileno(self):
        return 7

    def readline(self):
        return ""


def _stdin(monkeypatch, *, console):
    monkeypatch.setattr(sys, "stdin", _CharacterDevice())
    monkeypatch.setattr(main, "_is_console", lambda fd: console)


@pytest.fixture
def nul(monkeypatch):
    """stdin is NUL: isatty() True, no console mode."""
    _stdin(monkeypatch, console=False)


@pytest.fixture
def console(monkeypatch):
    """stdin is a console: isatty() True and a console mode."""
    _stdin(monkeypatch, console=True)


# ---------------------------------------------------------------------------
# The helper (IC1, IC2)
# ---------------------------------------------------------------------------

class TestTheHelper:

    def test_nul_is_not_a_terminal(self, nul):
        assert main._stdin_is_terminal() is False

    def test_a_console_is_one(self, console):
        assert main._stdin_is_terminal() is True

    def test_a_pipe_is_refused_without_asking_for_a_console_mode(
            self, monkeypatch):
        """isatty() False is the answer; the console half is not asked."""

        class _Pipe:
            def isatty(self):
                return False

            def fileno(self):
                return 5

        monkeypatch.setattr(sys, "stdin", _Pipe())
        monkeypatch.setattr(main, "_is_console", lambda fd: pytest.fail(
            "a pipe was asked for a console mode"))
        assert main._stdin_is_terminal() is False

    def test_the_console_is_asked_about_stdins_own_descriptor(
            self, monkeypatch):
        seen = []

        class _Device(_CharacterDevice):
            def fileno(self):
                return 11

        monkeypatch.setattr(sys, "stdin", _Device())
        monkeypatch.setattr(main, "_is_console",
                            lambda fd: seen.append(fd) or True)
        assert main._stdin_is_terminal() is True
        assert seen == [11]

    def test_a_stdin_with_no_descriptor_keeps_isattys_answer(
            self, monkeypatch):
        """IC2, the owner's choice. A wrapper or a test's stand-in: no real
        stdin reaches this case, and a secret is still safe there, because
        `_echo_off` asks the console itself."""

        class _NoDescriptor:
            def isatty(self):
                return True

            def fileno(self):
                raise OSError("no descriptor")

        monkeypatch.setattr(sys, "stdin", _NoDescriptor())
        monkeypatch.setattr(main, "_is_console", lambda fd: pytest.fail(
            "a stdin with no descriptor was asked for a console mode"))
        assert main._stdin_is_terminal() is True

    def test_no_stdin_at_all_is_not_a_terminal(self, monkeypatch):
        """pythonw: sys.stdin is None."""
        monkeypatch.setattr(sys, "stdin", None)
        assert main._stdin_is_terminal() is False

    def test_a_closed_stdin_is_not_a_terminal(self, monkeypatch, tmp_path):
        closed = open(tmp_path / "in.txt", "w", encoding="utf-8")
        closed.close()
        monkeypatch.setattr(sys, "stdin", closed)
        assert main._stdin_is_terminal() is False


class TestTheRealDevices:
    """No stand-ins: the device itself, opened as stdin."""

    def test_nul_itself_is_not_a_terminal(self, monkeypatch):
        """THE case. On Windows its isatty() is True, which is asserted so
        this test cannot pass for a reason that is not the fix; on POSIX
        /dev/null was never a tty."""
        with open(os.devnull, encoding="utf-8") as nul:
            if os.name == "nt":
                assert nul.isatty(), (
                    "Windows' isatty() no longer calls NUL a tty, so this "
                    "test no longer reaches the case it is for")
            monkeypatch.setattr(sys, "stdin", nul)
            assert main._stdin_is_terminal() is False

    def test_a_pipe_is_not_a_terminal(self, monkeypatch):
        read_fd, write_fd = os.pipe()
        try:
            with os.fdopen(read_fd, encoding="utf-8") as pipe:
                monkeypatch.setattr(sys, "stdin", pipe)
                assert main._stdin_is_terminal() is False
        finally:
            os.close(write_fd)

    def test_a_file_is_not_a_terminal(self, monkeypatch, tmp_path):
        path = tmp_path / "answers.txt"
        path.write_text("y\n", encoding="utf-8")
        with open(path, encoding="utf-8") as f:
            monkeypatch.setattr(sys, "stdin", f)
            assert main._stdin_is_terminal() is False

    @pytest.mark.skipif(os.name == "nt", reason="no pty; a Windows console "
                        "was measured in a console of its own instead")
    def test_a_pty_is_a_terminal(self, monkeypatch):
        """The positive on the real device, where a test can open one: a
        terminal is still a terminal, so nothing is refused that asked."""
        controller, follower = os.openpty()
        try:
            with os.fdopen(follower, encoding="utf-8",
                           closefd=False) as tty:
                monkeypatch.setattr(sys, "stdin", tty)
                assert main._stdin_is_terminal() is True
        finally:
            os.close(controller)
            os.close(follower)

    @pytest.mark.skipif(os.name != "nt", reason="the console half is Windows'")
    def test_nul_has_no_console_mode(self):
        with open(os.devnull, encoding="utf-8") as nul:
            assert main._is_console(nul.fileno()) is False

    @pytest.mark.skipif(os.name == "nt", reason="POSIX asks isatty() alone")
    def test_posix_asks_no_console_mode(self):
        """Any descriptor: isatty() has already answered by then."""
        with open(os.devnull, encoding="utf-8") as nul:
            assert main._is_console(nul.fileno()) is True

    def test_the_store_prompt_refuses_nul_itself(self, monkeypatch):
        """ROADMAP_v3 §124 KS5's guard on the real device, the case the
        defect was reported on: None, so the store's refusal names the
        missing terminal before any prompt."""
        with open(os.devnull, encoding="utf-8") as nul:
            monkeypatch.setattr(sys, "stdin", nul)
            assert main._store_passphrase_ask() is None


# ---------------------------------------------------------------------------
# Every guard (IC1). NUL refused before any prompt; a console still asks.
# ---------------------------------------------------------------------------

class TestTheStorePassphrase:
    """ROADMAP_v3 §124, KS5: the provider store's launch prompt."""

    def test_nul_is_refused_before_anything_is_asked(self, nul):
        assert main._store_passphrase_ask() is None

    def test_a_console_is_asked(self, console):
        assert callable(main._store_passphrase_ask())


class TestTheMaskedRead:
    """`readline_masked` printed its prompt on NUL, and only `_echo_off`
    refused, saying the terminal could not hide input."""

    def test_nul_prints_no_prompt_and_reads_nothing(self, nul, monkeypatch,
                                                    capsys):
        echo = []
        monkeypatch.setattr(main, "_echo_off", lambda: echo.append(1))
        assert main._StdinReader().readline_masked("Passphrase: ") is None
        assert capsys.readouterr().out == ""
        assert echo == []

    def test_a_console_is_asked(self, console, monkeypatch, capsys):
        restored = []
        monkeypatch.setattr(main, "_echo_off",
                            lambda: lambda: restored.append(1))
        monkeypatch.setattr(sys.stdin, "readline", lambda: "typed\n")
        assert main._StdinReader().readline_masked("Passphrase: ") == "typed"
        assert "Passphrase: " in capsys.readouterr().out
        assert restored == [1]


class TestTheFlushBeforeAQuestion:
    """ROADMAP_v3 §88 (A83): only a real terminal is flushed."""

    @staticmethod
    def _flushes(monkeypatch):
        seen = []
        if os.name == "nt":
            import msvcrt
            monkeypatch.setattr(msvcrt, "get_osfhandle", lambda fd: fd + 100)
            monkeypatch.setattr(main, "_flush_console_input", seen.append)
        else:
            import termios
            monkeypatch.setattr(termios, "tcflush",
                                lambda fd, which: seen.append(fd))
        main._StdinReader._flush_terminal()
        return seen

    def test_nul_is_not_flushed(self, nul, monkeypatch):
        assert self._flushes(monkeypatch) == []

    def test_a_console_is_flushed(self, console, monkeypatch):
        assert self._flushes(monkeypatch) == [107 if os.name == "nt" else 7]


class TestTheGrantPicker:
    """`--grant-tools` with no names shows a picker at a terminal."""

    @staticmethod
    def _authorise(monkeypatch):
        from core.reasoning import authorization

        picked = []
        monkeypatch.setattr(authorization, "candidates",
                            lambda: [("shell", "run a command")])
        monkeypatch.setattr(main, "_pick_tools_to_grant",
                            lambda offered: picked.append(offered) or set())
        main.build_research_authorization(main.GRANT_PICKER)
        return picked

    def test_nul_is_refused_before_the_picker(self, nul, monkeypatch,
                                              capsys):
        assert self._authorise(monkeypatch) == []
        assert "needs a terminal to show the picker" in capsys.readouterr().err

    def test_a_console_is_shown_the_picker(self, console, monkeypatch):
        assert self._authorise(monkeypatch) == [[("shell", "run a command")]]


class TestTheTrustQuestion:
    """ROADMAP_v2 §14, D17: the one-time trust question."""

    @pytest.fixture
    def project(self, tmp_path, monkeypatch):
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("USERPROFILE", str(home))
        monkeypatch.setenv("HOME", str(home))
        proj = tmp_path / "proj"
        (proj / ".venastine").mkdir(parents=True)
        (proj / ".venastine" / "settings.json").write_text(
            "{}", encoding="utf-8")
        return str(proj)

    def test_nul_gets_the_notice_and_no_question(self, nul, project,
                                                 monkeypatch, capsys):
        asked = []
        monkeypatch.setattr(main, "_ask", lambda p: asked.append(p) or "")
        main._ensure_workspace_trust(project, False)
        assert asked == []
        assert "--trust-project" in capsys.readouterr().out

    def test_a_console_is_asked(self, console, project, monkeypatch):
        asked = []
        monkeypatch.setattr(main, "_ask", lambda p: asked.append(p) or "n")
        main._ensure_workspace_trust(project, False)
        assert asked and "Trust this project" in asked[0]


class TestTheUserLevelServers:
    """§17, D31: a new user-level MCP server is acknowledged first."""

    @staticmethod
    def _pending(monkeypatch, asked):
        from mcp_client import config as mcp_config

        cfg = mcp_config.ServerConfig(
            name="srv", tier="user", path="<test>", transport="stdio",
            command="unused")
        monkeypatch.setattr(mcp_config, "is_known", lambda c: False)
        monkeypatch.setattr(main, "_ask", lambda p: asked.append(p) or "n")
        return main._confirm_user_level_servers({"srv": cfg})

    def test_nul_skips_it_without_asking(self, nul, monkeypatch, capsys):
        asked = []
        assert self._pending(monkeypatch, asked) == {}
        assert asked == []
        assert "not an interactive session" in capsys.readouterr().err

    def test_a_console_is_asked(self, console, monkeypatch):
        asked = []
        self._pending(monkeypatch, asked)
        assert len(asked) == 1


class TestTheInitQuestions:
    """§24: `--init` asks the kind and the write confirmation."""

    @staticmethod
    def _run(monkeypatch):
        from project_init import generator

        seen = {}

        def _generate(**kwargs):
            seen.update(kwargs)
            return {"text": "did nothing", "written": []}

        monkeypatch.setattr(generator, "generate", _generate)
        args = main.build_parser().parse_args(["--init", "--project-config"])
        assert main.run_init_command(args, "ANTHROPIC", "m") == 0
        return seen

    def test_nul_is_given_no_question(self, nul, monkeypatch):
        seen = self._run(monkeypatch)
        assert seen["confirm"] is None
        assert seen["choose_kind"] is None

    def test_a_console_is_asked(self, console, monkeypatch):
        seen = self._run(monkeypatch)
        assert callable(seen["confirm"])
        assert callable(seen["choose_kind"])


class TestTheChannelsBuiltForARun:
    """A run's three askers: chat's authorization (§21b, M16), a research
    run's review consent (§20, V6) and its wanted-sources channel
    (ROADMAP_v3 §113, WT5). None means headless, as on a pipe."""

    @pytest.mark.parametrize("build", ["build_chat_authorization",
                                       "build_review_consent",
                                       "build_sources_channel"])
    def test_nul_gets_none(self, nul, build):
        assert getattr(main, build)() is None

    @pytest.mark.parametrize("build", ["build_chat_authorization",
                                       "build_review_consent",
                                       "build_sources_channel"])
    def test_a_console_gets_one(self, console, build):
        assert getattr(main, build)() is not None


@pytest.mark.usefixtures("startup")
class TestCompareRuns:
    """ROADMAP_v3 §115 (ME1): `--compare-runs` asks before it sends claims
    to an embedder, unless `--allow-embedding` said yes already. Through
    main(), where the question is built."""

    @staticmethod
    def _compare(monkeypatch):
        import credentials
        from core.reasoning import run_variance

        seen = {}
        monkeypatch.setattr(credentials, "prepare_store",
                            lambda ask: seen.update(ask=ask) or [])

        def _fake(run_ids, *, confirm_embedding, **_kwargs):
            seen["confirm"] = confirm_embedding
            return "report"

        monkeypatch.setattr(run_variance, "compare", _fake)
        assert main.main(["--compare-runs", "aaaa", "bbbb"]) == 0
        return seen

    def test_nul_is_given_no_question(self, nul, monkeypatch):
        seen = self._compare(monkeypatch)
        assert seen["confirm"] is None
        assert seen["ask"] is None

    def test_a_console_is_asked(self, console, monkeypatch):
        seen = self._compare(monkeypatch)
        assert callable(seen["confirm"])
        assert callable(seen["ask"])


class TestTheSshForm:
    """ROADMAP_v3 §149 (ST34): `--ssh add` and `--ssh edit NAME` ask the
    form's questions at a terminal only, since a password typed into a pipe
    would land there unmasked. NUL is refused before the first question,
    in the same words."""

    @staticmethod
    def _add(monkeypatch, capsys):
        import argparse

        from tests.conftest import set_posture

        set_posture(monkeypatch, allow_ssh_backend=True)
        asked = []

        class _Reader:
            """The one stdin reader: records each question, then ends the
            input, as Ctrl+D does, so the form saves nothing."""

            def readline(self, prompt):
                asked.append(prompt)
                raise EOFError

            def readline_masked(self, prompt):
                asked.append(prompt)
                raise EOFError

        monkeypatch.setattr(main, "_stdin_reader", _Reader)
        code = main.run_ssh_command(argparse.Namespace(ssh=["add"]))
        return code, capsys.readouterr().out, asked

    def test_nul_is_refused_before_the_first_question(self, nul, monkeypatch,
                                                      capsys):
        code, out, asked = self._add(monkeypatch, capsys)
        assert (code, asked) == (1, [])
        assert "asks its questions at a terminal" in out

    def test_a_console_is_asked_the_form(self, console, monkeypatch, capsys):
        code, out, asked = self._add(monkeypatch, capsys)
        assert code == 1
        assert len(asked) == 1
        assert "Nothing was saved." in out
        assert "asks its questions at a terminal" not in out


# ---------------------------------------------------------------------------
# The census (IC3)
# ---------------------------------------------------------------------------

def _stdin_isatty_calls(tree):
    """Every `sys.stdin.isatty()` and `os.isatty(...)` call, as
    (enclosing function, line)."""
    found = []

    def visit(node, function):
        for child in ast.iter_child_nodes(node):
            inner = function
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                inner = child.name
            if isinstance(child, ast.Call) and isinstance(
                    child.func, ast.Attribute) and child.func.attr == "isatty":
                owner = child.func.value
                if ast.unparse(owner) in ("sys.stdin", "os"):
                    found.append((inner, child.lineno))
            visit(child, inner)

    visit(tree, None)
    return found


class TestEveryCheckAsksTheHelper:

    def test_no_production_code_asks_isatty_about_stdin_but_the_helper(self):
        """IC3. A new check written as `sys.stdin.isatty()` calls NUL a
        terminal again on Windows. Ask `main._stdin_is_terminal()`."""
        from tests.test_docs_consistency import _production_python

        stray = []
        for path in _production_python():
            with open(path, encoding="utf-8") as f:
                tree = ast.parse(f.read(), filename=path)
            name = os.path.basename(path)
            for function, line in _stdin_isatty_calls(tree):
                if (name, function) != ("main.py", "_stdin_is_terminal"):
                    stray.append(f"{path}:{line} in {function}")
        assert stray == [], (
            "ask main._stdin_is_terminal(), not isatty(), whether someone "
            "is at a terminal (ROADMAP_v3 §150, IC3): " + ", ".join(stray))

    def test_the_census_sees_both_spellings(self):
        """The guard on the guard: each spelling it looks for is found."""
        tree = ast.parse(
            "import os, sys\n"
            "def a():\n    return sys.stdin.isatty()\n"
            "def b():\n    return os.isatty(0)\n"
            "def c():\n    return sys.stdout.isatty()\n")
        assert _stdin_isatty_calls(tree) == [("a", 3), ("b", 5)]
