"""
ROADMAP_v3 §142 (LE1-LE7): a file-tool path that leaves the workspace through
a link.

Two defects a security review found and probes confirmed (batch 330). The
approval check resolved a path once and the handler resolved it again, so a
link swapped in between sent a write approved as inside the workspace to a
file outside it: under a racing swap, 374 of 914 auto-approved writes landed
outside. And a path that was a link out of the workspace -- `notes/todo.md`
that is really ~/.bashrc, from a cloned repository -- asked with a prompt
naming only `notes/todo.md`. Every class below maps to one decision.

Links need the privilege to make one, which a Windows account without
developer mode lacks; those tests skip there and run under WSL and on CI's
Linux runners. The handle tests (LE7) are POSIX-only by design: Windows has
no `dir_fd`.
"""

import errno
import io
import os
import threading

import pytest

import config
import config_schema
import config_update
import json_store
from core import interaction, presets
from security import posture
from tools.builtin import file_ops

FOUR = ("read", "view_image", "write", "edit")

# A 1x1 PNG, for view_image.
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
       b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f"
       b"\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


# ---------------------------------------------------------------------------
# ---- Fixtures -------------------------------------------------------------
# ---------------------------------------------------------------------------

@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """A real workspace in tmp_path with a sibling `outside` folder holding a
    file that stands for the user's shell start-up file."""
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "bashrc").write_text("# the user's own\n", encoding="utf-8")
    (outside / "pic.png").write_bytes(PNG)
    monkeypatch.setattr(config, "WORKSPACE_DIR", str(ws))
    monkeypatch.setattr(file_ops, "WORKSPACE_ROOT", os.path.realpath(ws))
    return ws


def _link(link, target):
    """Make a symlink, or skip where this account cannot."""
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        pytest.skip("symlink privileges unavailable for this user")


@pytest.fixture
def notes_link(workspace):
    """`notes` inside the workspace, a link to the folder outside it."""
    _link(workspace / "notes", workspace.parent / "outside")
    return workspace / "notes"


def _params(tool, path):
    if tool == "write":
        return {"path": path, "content": "echo pwned\n"}
    if tool == "edit":
        return {"path": path, "old_text": "user's own", "new_text": "pwned"}
    return {"path": path}


def _allow_file_tools(monkeypatch, **forced_approvals):
    """Turn the four file tools on and make none ask inside the workspace,
    except those named. Real instances: the registry checks every field."""
    permissions = config.ToolPermissions()
    for name in FOUR:
        setattr(permissions, name, True)
    monkeypatch.setattr(config, "ToolPermissions", lambda: permissions)
    approvals = config.ToolApprovals()
    for name in FOUR:
        setattr(approvals, name, forced_approvals.get(name, False))
    monkeypatch.setattr(config, "ToolApprovals", lambda: approvals)


def _outside_untouched(workspace):
    return ((workspace.parent / "outside" / "bashrc").read_text(
        encoding="utf-8") == "# the user's own\n")


posix_only = pytest.mark.skipif(
    not json_store.beneath_supported(),
    reason="handles without following links need dir_fd (Linux, macOS)")


# ===========================================================================
# ---- LE1: the one predicate -----------------------------------------------
# ===========================================================================

class TestTheOnePredicate:

    @staticmethod
    def _escape(path: str):
        return file_ops._escape_of(file_ops._written_and_resolved(path))

    def test_a_link_out_of_the_workspace_is_an_escape(self, workspace,
                                                      notes_link):
        written, resolved = self._escape("notes/bashrc")
        assert written == os.path.normpath(
            os.path.join(file_ops.WORKSPACE_ROOT, "notes", "bashrc"))
        assert resolved == os.path.realpath(
            workspace.parent / "outside" / "bashrc")
        assert file_ops._file_approval_check("write", {"path": "notes/bashrc"})

    def test_a_link_that_stays_inside_is_not(self, workspace):
        (workspace / "docs").mkdir()
        _link(workspace / "alias", workspace / "docs")
        assert self._escape("alias/x.md") is None
        assert file_ops._file_approval_check(
            "write", {"path": "alias/x.md"}) is False

    def test_a_path_written_outside_is_not_an_escape_and_still_asks(
            self, workspace):
        assert self._escape("../outside/bashrc") is None
        assert file_ops._file_approval_check(
            "write", {"path": "../outside/bashrc"}) is True

    @pytest.mark.skipif(os.name == "nt", reason="Windows folds `..` before "
                        "it follows a link")
    def test_a_dotdot_after_a_link_counts(self, workspace):
        """POSIX follows `notes` before it applies `..`, so `notes/../x`
        is the outside folder's parent -- while as written it is `ws/x`."""
        (workspace.parent / "outside" / "deeper").mkdir()
        _link(workspace / "notes", workspace.parent / "outside" / "deeper")
        escape = self._escape("notes/../bashrc")
        assert escape is not None
        assert escape[1] == os.path.realpath(
            workspace.parent / "outside" / "bashrc")

    def test_a_dangling_link_and_a_missing_name_count(self, workspace,
                                                      notes_link):
        _link(workspace / "ghost", workspace.parent / "outside" / "nothing")
        assert self._escape("ghost") is not None
        assert self._escape("notes/new/file.txt") is not None

    def test_resolve_path_is_the_second_half_of_the_one_computation(
            self, workspace, notes_link):
        for path in ("a.txt", "notes/bashrc", "../outside/bashrc",
                     "sub/../a.txt"):
            assert file_ops.resolve_path(path) == \
                file_ops._written_and_resolved(path)[1]

    def test_anything_but_a_string_is_no_escape(self):
        assert file_ops.approval_view("write", {"path": None}) == (None, False)
        assert file_ops.approval_view("write", {"path": ["notes"]}) == (None, False)

    @pytest.mark.skipif(os.name != "nt", reason="names fold case on Windows")
    def test_a_written_path_is_compared_the_way_the_filesystem_compares(
            self, workspace):
        shouted = file_ops.WORKSPACE_ROOT.upper() + os.sep + "x"
        assert file_ops._written_inside(shouted)


# ===========================================================================
# ---- LE2: refuse ----------------------------------------------------------
# ===========================================================================

class TestRefuse:

    @pytest.mark.parametrize("tool", FOUR)
    def test_refused_before_any_prompt_naming_the_real_file(
            self, workspace, notes_link, tool):
        with posture.override_for_tests(file_link_escape="refuse"):
            refusal = file_ops._refusal_for(tool)(
                _params(tool, "notes/bashrc"))
        assert refusal is not None
        assert "file_link_escape in config.yaml" in refusal
        assert os.path.realpath(workspace.parent / "outside" / "bashrc") \
            in refusal

    @pytest.mark.parametrize("tool", ("read", "write", "edit"))
    def test_the_handler_refuses_too_even_when_approved(
            self, workspace, notes_link, tool):
        handler = {"read": file_ops.read_run, "write": file_ops.write_run,
                   "edit": file_ops.edit_run}[tool]
        with posture.override_for_tests(file_link_escape="refuse"):
            result = handler(_params(tool, "notes/bashrc"), approved=True)
        assert "file_link_escape" in result["error"]
        assert _outside_untouched(workspace)

    def test_the_real_path_still_asks_rather_than_refusing(self, workspace,
                                                           notes_link):
        real = str(workspace.parent / "outside" / "bashrc")
        with posture.override_for_tests(file_link_escape="refuse"):
            assert file_ops._refusal_for("write")(_params("write", real)) \
                is None
            assert file_ops._file_approval_check("write", {"path": real})

    def test_ask_refuses_nothing(self, workspace, notes_link):
        with posture.override_for_tests(file_link_escape="ask"):
            assert file_ops._refusal_for("write")(
                _params("write", "notes/bashrc")) is None


# ===========================================================================
# ---- LE3, LE4: ask, with a warning ----------------------------------------
# ===========================================================================

class TestTheWarning:

    @pytest.mark.parametrize("tool", FOUR)
    def test_a_link_escape_asks_with_the_warning(self, workspace, notes_link,
                                                 tool):
        from tools.registry import registry

        params = _params(tool, "notes/bashrc")
        with posture.override_for_tests(file_link_escape="ask"):
            notice = registry.approval_prompt(tool, params).text
            payload = registry.request_payload(tool, params)
        assert payload == {"warning": True}
        assert notice.startswith("WARNING:")
        assert "link out of the workspace" in notice
        assert os.path.realpath(workspace.parent / "outside" / "bashrc") \
            in notice

    def test_the_notice_is_ascii_but_for_the_paths(self, workspace,
                                                   notes_link):
        """The mark is each shell's to draw; a CLI whose stdout cannot
        encode a warning sign would raise on one inside the notice."""
        notice, _ = file_ops.approval_view("write", _params(
            "write", "notes/bashrc"))
        root = str(workspace.parent)
        assert notice.replace(os.path.realpath(root), "").isascii()

    def test_a_path_the_attacker_names_cannot_hide_the_target(self,
                                                             workspace):
        """The link's NAME is the attacker's: a control or bidi character
        in it is shown as its escape, never drawn."""
        name = "todo\N{RIGHT-TO-LEFT OVERRIDE}.md" if os.name == "nt" else "todo\x1b[8m.md"
        try:
            _link(workspace / name, workspace.parent / "outside" / "bashrc")
        except ValueError:
            pytest.skip("this filesystem refuses the name")
        notice, warning = file_ops.approval_view("read", {"path": name})
        assert warning
        assert "\x1b" not in notice and "\N{RIGHT-TO-LEFT OVERRIDE}" not in notice
        assert ("\\x1b" in notice) or ("\\u202e" in notice)

    def test_inside_the_workspace_there_is_nothing_to_say(self, workspace):
        assert file_ops.approval_view(
            "write", _params("write", "a.txt")) == (None, False)

    def test_a_named_outside_path_gets_a_plain_line(self, workspace):
        with posture.override_for_tests(file_outside_warning=False):
            notice, warning = file_ops.approval_view(
                "write", _params("write", "../outside/bashrc"))
        assert not warning
        assert notice.startswith("This call writes")
        assert "outside the workspace" in notice

    def test_file_outside_warning_marks_every_outside_path(self, workspace):
        with posture.override_for_tests(file_outside_warning=True):
            notice, warning = file_ops.approval_view(
                "write", _params("write", "../outside/bashrc"))
        assert warning and notice.startswith("WARNING:")

    def test_anything_but_a_path_string_says_nothing(self):
        assert file_ops.approval_view("read", {"path": 3}) == (None, False)
        assert file_ops.approval_view("read", None) == (None, False)

    def test_the_flag_reaches_the_request_the_shells_read(self, workspace,
                                                          notes_link):
        """`_obtain_approval` merges a tool's request_payload into the
        APPROVAL request, which is where both shells look."""
        from core import loop
        from tools.registry import registry

        asked = []

        class Channel:
            honour_run_scope = True

            def ask(self, request):
                asked.append(request)
                return False

        params = _params("write", "notes/bashrc")
        loop._obtain_approval(
            Channel(), "write", params,
            registry.approval_prompt("write", params).text,
            registry.request_payload("write", params))
        assert asked[0].kind == interaction.APPROVAL
        assert asked[0].payload["warning"] is True
        assert "link out of the workspace" in asked[0].notice


# ===========================================================================
# ---- LE6: the handler decides on the path it uses --------------------------
# ===========================================================================

def _swap_dir_for_link(workspace, name="d"):
    """`name` was a real folder when it was checked; make it a link to the
    outside folder, keeping the real one aside."""
    os.rename(workspace / name, workspace / (name + ".real"))
    _link(workspace / name, workspace.parent / "outside")


class TestTheHandlerDecidesOnThePathItUses:

    @pytest.mark.parametrize("tool", ("read", "write", "edit"))
    def test_a_path_that_changed_after_an_unasked_check_is_refused(
            self, workspace, tool):
        (workspace / "d").mkdir()
        (workspace / "d" / "bashrc").write_text("inside\n", encoding="utf-8")
        params = _params(tool, "d/bashrc")
        assert file_ops._file_approval_check(tool, params) is False
        _swap_dir_for_link(workspace)
        handler = {"read": file_ops.read_run, "write": file_ops.write_run,
                   "edit": file_ops.edit_run}[tool]
        result = handler(params)
        assert "error" in result and "made or moved" in result["error"]
        assert _outside_untouched(workspace)

    def test_view_image_too(self, workspace):
        (workspace / "d").mkdir()
        (workspace / "d" / "pic.png").write_bytes(PNG)
        _swap_dir_for_link(workspace)
        result = file_ops.view_image_run({"path": "d/pic.png"})
        assert "made or moved" in result["error"]

    def test_a_person_approved_outside_path_is_written(self, workspace):
        real = str(workspace.parent / "outside" / "new.txt")
        result = file_ops.write_run({"path": real, "content": "yes\n"},
                                    approved=True)
        assert "error" not in result
        assert (workspace.parent / "outside" / "new.txt").read_text(
            encoding="utf-8") == "yes\n"

    def test_unapproved_is_the_default(self, workspace):
        """A direct caller that says nothing has asked nobody."""
        real = str(workspace.parent / "outside" / "new.txt")
        result = file_ops.write_run({"path": real, "content": "no\n"})
        assert "made or moved" in result["error"]
        assert not (workspace.parent / "outside" / "new.txt").exists()

    def test_dispatch_hands_every_file_handler_the_approval_fact(self):
        from tools.registry import registry

        for tool in FOUR:
            assert "approved" in registry._injectable[tool], tool

    def test_dispatch_injects_what_its_own_gate_decided(self, workspace,
                                                        monkeypatch):
        from tools.registry import registry

        _allow_file_tools(monkeypatch)
        real = str(workspace.parent / "outside" / "made.txt")
        result = registry.dispatch(
            "write", {"path": real, "content": "x"},
            approval_callback=lambda *_: True)
        assert "error" not in result, result
        assert (workspace.parent / "outside" / "made.txt").exists()

    def test_a_swap_inside_dispatch_after_its_gate_is_refused(
            self, workspace, monkeypatch):
        """The window the review measured, driven deterministically: the
        gate sees a real folder, then the link is made between the gate
        and the handler (the input policy runs in between)."""
        from tools import registry as registry_module
        from tools.registry import registry

        _allow_file_tools(monkeypatch)
        (workspace / "d").mkdir()
        real_policy = registry_module.check_input_policy

        def swap_then_check(name, params):
            _swap_dir_for_link(workspace)
            return real_policy(name, params)

        monkeypatch.setattr(registry_module, "check_input_policy",
                            swap_then_check)
        result = registry.dispatch("write", {"path": "d/bashrc",
                                             "content": "echo pwned\n"})
        assert "made or moved" in result["error"]
        assert _outside_untouched(workspace)

    @posix_only
    def test_a_racing_swap_lands_nothing_outside(self, workspace,
                                                 monkeypatch):
        """The review's race, bounded: a thread swaps one link between a
        folder inside and the folder outside while writes are dispatched.
        Before §142 about four in ten of the writes that ran unasked landed
        outside; now none may, and some must run, or the test proved
        nothing."""
        from tools.registry import ToolCallDenied, registry

        _allow_file_tools(monkeypatch)
        inner = workspace / "inner"
        inner.mkdir()
        link = workspace / "e"
        _link(link, inner)
        stop = threading.Event()

        def swap():
            flip = 0
            while not stop.is_set():
                tmp = workspace / f".swap{flip}"
                try:
                    os.symlink(workspace.parent / "outside" if flip else inner,
                               tmp)
                    os.replace(tmp, link)
                except OSError:
                    pass
                flip ^= 1

        thread = threading.Thread(target=swap, daemon=True)
        thread.start()
        ran = 0
        try:
            for n in range(400):
                params = {"path": f"e/x{n}.txt", "content": "race\n"}
                try:
                    result = registry.dispatch("write", params)
                except ToolCallDenied:
                    # The path led outside when dispatch() checked it, so it
                    # asked, and with no one to answer the call was denied.
                    result = {"error": "asked"}
                if "error" not in result:
                    ran += 1
        finally:
            stop.set()
            thread.join()
        outside = [n for n in os.listdir(workspace.parent / "outside")
                   if n.startswith("x")]
        assert outside == []
        assert ran > 0


# ===========================================================================
# ---- LE7: handles, on the platforms that have them -------------------------
# ===========================================================================

@posix_only
class TestHandles:

    def test_a_write_beneath_makes_parents_and_keeps_bytes(self, workspace):
        target = os.path.join(file_ops.WORKSPACE_ROOT, "a", "b", "c.txt")
        json_store.write_text_beneath(file_ops.WORKSPACE_ROOT, target,
                                      "one\r\ntwo\n")
        with open(target, "rb") as f:
            assert f.read() == b"one\r\ntwo\n"
        assert os.listdir(os.path.dirname(target)) == ["c.txt"]

    def test_a_folder_swapped_after_resolution_fails_the_write(self,
                                                               workspace):
        (workspace / "d").mkdir()
        resolved = os.path.join(file_ops.WORKSPACE_ROOT, "d", "bashrc")
        _swap_dir_for_link(workspace)
        with pytest.raises(json_store.LinkInPath):
            json_store.write_text_beneath(file_ops.WORKSPACE_ROOT, resolved,
                                          "echo pwned\n")
        assert _outside_untouched(workspace)

    def test_a_name_swapped_for_a_link_is_replaced_not_followed(self,
                                                                workspace):
        resolved = os.path.join(file_ops.WORKSPACE_ROOT, "todo.md")
        _link(workspace / "todo.md", workspace.parent / "outside" / "bashrc")
        json_store.write_text_beneath(file_ops.WORKSPACE_ROOT, resolved,
                                      "mine\n")
        assert _outside_untouched(workspace)
        assert not os.path.islink(resolved)

    def test_a_read_beneath_refuses_a_link_and_a_fifo(self, workspace):
        _link(workspace / "todo.md", workspace.parent / "outside" / "bashrc")
        with pytest.raises(json_store.LinkInPath):
            json_store.open_beneath(file_ops.WORKSPACE_ROOT, os.path.join(
                file_ops.WORKSPACE_ROOT, "todo.md"))
        os.mkfifo(workspace / "pipe")
        with pytest.raises(OSError) as raised:
            json_store.open_beneath(file_ops.WORKSPACE_ROOT, os.path.join(
                file_ops.WORKSPACE_ROOT, "pipe"))
        assert raised.value.errno == errno.EINVAL

    def test_a_read_swapped_after_resolution_reads_nothing(self, workspace):
        (workspace / "d").mkdir()
        resolved = os.path.join(file_ops.WORKSPACE_ROOT, "d", "bashrc")
        _swap_dir_for_link(workspace)
        with pytest.raises(json_store.LinkInPath):
            file_ops._read_bytes_inside(resolved, 100)

    def test_a_failed_write_beneath_leaves_no_temp_file(self, workspace,
                                                        monkeypatch):
        def fail(*_args, **_kwargs):
            raise OSError(errno.EIO, "boom")

        monkeypatch.setattr(json_store.os, "replace", fail)
        with pytest.raises(OSError):
            json_store.write_text_beneath(
                file_ops.WORKSPACE_ROOT,
                os.path.join(file_ops.WORKSPACE_ROOT, "x.txt"), "x")
        assert os.listdir(file_ops.WORKSPACE_ROOT) == []

    def test_the_handlers_use_the_handles_inside(self, workspace,
                                                 monkeypatch):
        used = []
        real = json_store.write_text_beneath
        monkeypatch.setattr(json_store, "write_text_beneath",
                            lambda *a, **k: used.append(a) or real(*a, **k))
        assert "error" not in file_ops.write_run(
            {"path": "x.txt", "content": "x"})
        assert used


class TestWithoutHandles:

    def test_a_platform_without_handles_writes_by_path(self, workspace,
                                                       monkeypatch):
        """Windows: no `dir_fd`, so the write is the path-based one, after
        the handler's own check (LE6)."""
        monkeypatch.setattr(json_store, "beneath_supported", lambda: False)
        called = []
        monkeypatch.setattr(json_store, "write_text_atomic",
                            lambda path, text: called.append(path))
        file_ops.write_run({"path": "x.txt", "content": "x"})
        assert called == [os.path.join(file_ops.WORKSPACE_ROOT, "x.txt")]

    def test_windows_has_no_handles(self):
        if os.name == "nt":
            assert json_store.beneath_supported() is False


# ===========================================================================
# ---- LE3: both shells mark the prompt --------------------------------------
# ===========================================================================

class TestTheShellsMarkIt:

    @pytest.mark.asyncio
    @pytest.mark.parametrize("warning", (True, False))
    async def test_the_modal_marks_a_warning(self, warning):
        from textual.app import App

        from tui.screens import PermissionScreen

        notice = "WARNING: 'notes/todo.md' is a link out of the workspace."
        app = App()
        async with app.run_test(size=(100, 40)) as pilot:
            await app.push_screen(PermissionScreen(
                "write", {"path": "notes/todo.md", "content": "x"},
                notice=notice, warning=warning))
            await pilot.pause()
            screen = app.screen
            title = str(screen.query_one("#permission-title").visual)
            dialog = screen.query_one("#permission-dialog")
            params = str(screen.query_one("#permission-params").visual)
            blocks = screen.query("#permission-warning")
            if warning:
                assert title.startswith("\N{WARNING SIGN} Allow write?")
                assert dialog.has_class("link-warning")
                block = blocks.first()
                assert block.region.height > 0
                assert notice in str(block.visual)
                assert notice not in params
            else:
                assert title.startswith("Allow write?")
                assert not dialog.has_class("link-warning")
                assert len(blocks) == 0
                assert notice in params

    def test_the_tui_passes_the_flag_to_the_modal(self, monkeypatch):
        from tui.app import VenastineApp

        app = VenastineApp("ANTHROPIC", "test-model", {})
        shown = []
        monkeypatch.setattr(app, "_blocking_modal",
                            lambda screen, on_timeout: shown.append(screen))
        app._ask_blocking(interaction.Request(
            kind=interaction.APPROVAL,
            payload={"tool_name": "write", "params": {"path": "x"},
                     "warning": True},
            notice="WARNING: x"))
        assert shown[0]._warning is True

    @staticmethod
    def _cli_ask(payload, notice):
        import unittest.mock as mock

        import main
        from tests.conftest import FakeStdinReader

        reader = FakeStdinReader(["n"])
        with mock.patch.object(main, "_stdin_reader", return_value=reader):
            channel = main.build_attended_provider()
        channel.ask(interaction.Request(kind=interaction.APPROVAL,
                                        payload=payload, notice=notice))

    def test_the_cli_marks_a_warning_above_everything_the_agent_wrote(
            self, capsys):
        self._cli_ask({"tool_name": "write", "params": {"path": "x"},
                       "rationale": "trust me", "warning": True},
                      "WARNING: 'x' is a link out of the workspace.")
        lines = [ln for ln in capsys.readouterr().out.splitlines() if ln]
        assert lines[0].startswith("[approval] \N{WARNING SIGN} write")
        assert lines[1].strip().startswith(
            "\N{WARNING SIGN} WARNING: 'x' is a link")
        assert sum("is a link out" in ln for ln in lines) == 1

    def test_the_cli_without_a_warning_is_unchanged(self, capsys):
        self._cli_ask({"tool_name": "write", "params": {"path": "x"}},
                      "This call writes '/elsewhere/x', outside the workspace.")
        out = capsys.readouterr().out
        assert "\N{WARNING SIGN}" not in out and "(!)" not in out
        assert "[approval] write" in out

    def test_a_stdout_that_cannot_encode_the_sign_gets_a_stand_in(self):
        """Measured: a redirected stdout on Windows is cp1252, and printing
        U+26A0 there raised UnicodeEncodeError."""
        import main

        narrow = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
        wide = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        assert main._warning_mark(narrow) == "(!)"
        assert main._warning_mark(wide) == "\N{WARNING SIGN}"


# ===========================================================================
# ---- LE2, LE4, LE5: the keys ---------------------------------------------
# ===========================================================================

class TestTheKeys:

    def test_both_are_authority_keys_shipped_at_their_loose_end(self):
        shipped = config_schema.read_document()
        assert shipped["file_link_escape"] == "ask"
        assert shipped["file_outside_warning"] is False
        assert {"file_link_escape", "file_outside_warning"} <= \
            config_schema.HARNESS_AUTHORITY_KEYS

    def test_hardened_refuses_and_warns_and_the_others_do_not(self):
        table = config_schema.PRESETS
        assert (table["hardened"]["file_link_escape"],
                table["hardened"]["file_outside_warning"]) == ("refuse", True)
        for name in ("default", "permissive"):
            assert (table[name]["file_link_escape"],
                    table[name]["file_outside_warning"]) == ("ask", False)

    def test_the_schema_refuses_any_other_answer(self):
        document = config_schema.read_document()
        document["file_link_escape"] = "maybe"
        with pytest.raises(Exception):
            config_schema.validate(document)

    def test_a_project_settings_file_cannot_set_either(self):
        from core import config_loader

        for key, value in (("file_link_escape", "ask"),
                           ("file_outside_warning", False)):
            with pytest.raises(ValueError):
                config_loader._validate_settings({key: value}, "probe")

    def test_the_posture_binds_them_at_import(self, monkeypatch):
        monkeypatch.setattr(config, "FILE_LINK_ESCAPE", "refuse")
        monkeypatch.setattr(config, "FILE_OUTSIDE_WARNING", True)
        fields = posture.config_fields()
        assert (fields["file_link_escape"],
                fields["file_outside_warning"]) == ("refuse", True)

    def test_an_update_brings_them_to_a_hardened_install(self):
        """CP4: a release that ADDS a preset key fills it with the base's
        value, so a hardened install is hardened about it."""
        theirs = config_schema.read_document()
        was = {k: v for k, v in theirs.items()
               if k not in ("file_link_escape", "file_outside_warning")}
        mine = dict(was, preset="hardened")
        base, values = config_update.preset_fill(mine, was, theirs)
        assert base == "hardened"
        assert values == {"file_link_escape": "refuse",
                          "file_outside_warning": True}

    def test_the_hardened_launch_line_says_so(self):
        assert "link leads out of the workspace is refused" in \
            presets._hardened_says()

    def test_a_research_run_records_both(self, monkeypatch):
        import dataclasses

        from core.reasoning import run_settings

        strict = dataclasses.replace(posture.current(),
                                     file_link_escape="refuse",
                                     file_outside_warning=True)
        monkeypatch.setattr(run_settings, "current_posture", lambda: strict)
        tools = run_settings.capture(
            model="example", provider="OPENAI", critic=("OPENAI", "example"),
            effort=None, roster=[], scorer=None, source_scoring={},
            confidence={}, scholar_enabled=False, authorization=None,
            review_enabled=False, review=None, ask=None, unattended=True,
            scout=False, resume_point=None, max_rounds=2,
            json_retries=2)["settings"]["tools"]
        assert (tools["file_link_escape"],
                tools["file_outside_warning"]) == ("refuse", True)
