"""
test_config_merge_and_confirm.py

Batch 292, ROADMAP_v3 §119 (MR1, UC1, UC2). Two ways a write to
`config.yaml` lost something the user had set, both found by an outside
review and measured on 0.3.31 before anything changed:

- MR1. An update's merge that stopped after the live write -- at the mirror,
  the baseline or the version -- was retried at the next launch, and the
  retry read the merged file as the one npm had shipped. It recorded that as
  the baseline, so the user's own values were no longer deviations, and the
  update after put the defaults back over them. Stopped at the mirror, the
  retry also pinned the old release's defaults (the review's case).
- UC1 and UC2. `/config`'s confirmation for an authority key wrote the
  document read when it opened, so a hand edit saved while it waited was
  replaced. Every writer now checks that the file still holds the text its
  change was built from, and `/config` builds the change again on the file
  as it is.

THE LIVE `config.yaml` IS NEVER WRITTEN HERE: every test runs on a copy in
`tmp_path`, the rule test_config_update.py and test_config_edit.py state.
"""

import contextlib
import json
import os
import shutil
import tempfile
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import config_edit
import config_schema
import config_update
from deploy.hosted import single_user
from tests.test_config_update import _read, _set_scalar, _write
from tui.app import VenastineApp, _cmd_config

#: The staged copy and its tag, by the names a person finds in the state
#: directory. Spelled out rather than read off the module, so this file says
#: what is on disk.
INCOMING = "incoming.yaml"
INCOMING_VERSION = "incoming.version"


def _value(path, key):
    return config_schema.read_document(str(path))[key]


def _writing(directory) -> list:
    """Part-written files a save left behind."""
    return [name for name in os.listdir(directory) if ".writing" in name]


# ---------------------------------------------------------------------------
# ---- MR1: a merge that stopped part way -----------------------------------
# ---------------------------------------------------------------------------

@pytest.fixture
def box(tmp_path, monkeypatch):
    """An install that adopted 0.2.0, the user's `max_output_tokens: 31337` mirrored
    at the end of a session, and npm's 0.3.0 just written over it: a release
    whose `max_steps` default moved from the shipped 250 to 55.

    test_config_update.py's `install` fixture with the update applied, and
    CONFIG_HOME moved for the reason that fixture gives.
    """
    root = tmp_path / "package"
    root.mkdir()
    live = root / "config.yaml"
    shutil.copyfile(config_schema.CONFIG_PATH, live)
    monkeypatch.setattr(config_schema, "CONFIG_PATH", str(live))
    monkeypatch.setattr(config_update, "LIVE", str(live))
    monkeypatch.setattr(config_update, "CONFIG_HOME",
                        str(tmp_path / "config-home"))
    config_edit.forget_document()
    state = tmp_path / "state"

    def bump(version):
        (root / "package.json").write_text(
            json.dumps({"version": version}), encoding="utf-8")

    def run():
        config_edit.forget_document()
        return config_update.reconcile(state=str(state), live=str(live))

    bump("0.2.0")
    original = _read(live)
    assert _value(live, "max_output_tokens") == 32000
    assert _value(live, "max_steps") == 250
    config_update.reconcile(state=str(state), live=str(live), first_run=True)
    _set_scalar(str(live), "max_output_tokens", 31337)
    assert config_update.mirror(
        state=str(state), live=str(live)).action == "mirrored"

    _write(live, original)
    _set_scalar(str(live), "max_steps", 55)
    bump("0.3.0")
    yield SimpleNamespace(root=root, live=live, state=state, run=run,
                          bump=bump, shipped=_read(live))
    config_edit.forget_document()


#: Each line of the merge a launch can stop at, by the file it is writing.
STOPS = {
    "staging the shipped copy": INCOMING,
    "writing config.yaml": "config.yaml",
    "saving the mirror": "yours.yaml",
    "saving the baseline": "shipped.yaml",
    "saving the version": "version",
}


class _FullDisk:
    """A file being written that runs out of room half way through."""

    def __init__(self, handle):
        self._handle = handle

    def write(self, data):
        self._handle.write(data[:len(data) // 2])
        self._handle.flush()
        raise OSError(28, "No space left on device")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._handle.close()
        return False

    def __getattr__(self, name):
        return getattr(self._handle, name)


def _is_for(path, target) -> bool:
    """`target` itself, or a part-written copy of it beside it."""
    name = os.path.basename(str(path))
    return name == target or (name.startswith(target + ".")
                              and name.endswith(".writing"))


def _stopped_at(box, monkeypatch, target):
    """One launch whose disk fills while it writes `target`."""
    with _disk_fills_writing(monkeypatch, target):
        return box.run()


@contextlib.contextmanager
def _disk_fills_writing(monkeypatch, target):
    """The disk fills while `target` is being written.

    THROUGH THE CALLS EVERY VERSION OF THE MERGE MAKES, so the same stop
    lands on the code before §119 too: a state file is opened by name and
    written, whether straight over itself or into a copy that is then
    renamed. `config.yaml` is written through a temp file `mkstemp` opened,
    which this cannot see, so that stop is the rename.
    """
    real_open, real_replace = open, os.replace

    def opened(file, mode="r", *args, **kwargs):
        handle = real_open(file, mode, *args, **kwargs)
        if (isinstance(file, (str, os.PathLike)) and set(mode) & set("wax")
                and _is_for(file, target)):
            return _FullDisk(handle)
        return handle

    def replaced(source, destination, *args, **kwargs):
        if os.path.basename(str(destination)) == target == "config.yaml":
            raise OSError(28, "No space left on device")
        return real_replace(source, destination, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr("builtins.open", opened)
        patch.setattr(os, "replace", replaced)
        yield


def _then_another_update(box, max_steps=60):
    """npm writes 0.4.0, whose `max_steps` default moved again."""
    _write(box.live, box.shipped)
    _set_scalar(str(box.live), "max_steps", max_steps)
    box.bump("0.4.0")
    return box.run()


@pytest.mark.parametrize("stop", list(STOPS))
class TestAMergeThatStoppedPartWay:
    """The probe's three stops after the live write lost the user's value
    at the update after the retry; the stop at the mirror also pinned the
    old default. The stops at staging and at the live write are the two
    before anything is changed, which a retry has always had to survive."""

    def test_the_launch_it_stopped_says_so(self, box, monkeypatch, stop):
        report = _stopped_at(box, monkeypatch, STOPS[stop])
        assert report.action == "failed"
        assert report.lines(), "a failure with nothing said is a silent one"
        assert _read(box.state / config_update.VERSION_FILE) == "0.2.0"

    def test_the_file_it_was_replacing_is_left_whole(self, box, monkeypatch,
                                                     stop):
        target = (box.live if STOPS[stop] == "config.yaml"
                  else box.state / STOPS[stop])
        before = target.read_bytes() if target.exists() else None
        _stopped_at(box, monkeypatch, STOPS[stop])
        assert (target.read_bytes() if target.exists() else None) == before
        assert _writing(box.state) == [] and _writing(box.root) == []

    def test_the_retry_keeps_your_value_and_takes_the_new_default(
            self, box, monkeypatch, stop):
        _stopped_at(box, monkeypatch, STOPS[stop])
        assert box.run().action == "updated"
        assert _value(box.live, "max_output_tokens") == 31337
        assert _value(box.live, "max_steps") == 55, (
            "the retry pinned the old release's default as a user edit")

    def test_the_retry_records_what_was_shipped_as_the_baseline(
            self, box, monkeypatch, stop):
        _stopped_at(box, monkeypatch, STOPS[stop])
        box.run()
        assert _read(box.state / config_update.SHIPPED_FILE) == box.shipped, (
            "the baseline is not what 0.3.0 shipped")
        assert _read(box.state / config_update.YOURS_FILE) == _read(box.live)
        assert _read(box.state / config_update.VERSION_FILE) == "0.3.0"

    def test_your_value_survives_the_update_after(self, box, monkeypatch,
                                                  stop):
        """Where the measurement lost it: the retry had recorded the merged
        file as the baseline, so 31337 was no longer a deviation."""
        _stopped_at(box, monkeypatch, STOPS[stop])
        box.run()
        report = _then_another_update(box)
        assert report.action == "updated"
        assert _value(box.live, "max_output_tokens") == 31337
        assert _value(box.live, "max_steps") == 60

    def test_nothing_is_left_staged(self, box, monkeypatch, stop):
        _stopped_at(box, monkeypatch, STOPS[stop])
        box.run()
        names = os.listdir(box.state)
        assert INCOMING not in names
        assert INCOMING_VERSION not in names
        assert _writing(box.state) == []


class TestWhatARetryTrusts:
    """The staged copy is the baseline only when it is this version's."""

    def test_an_update_that_did_not_stop_leaves_nothing_staged(self, box):
        assert box.run().action == "updated"
        assert _value(box.live, "max_output_tokens") == 31337
        assert _read(box.state / config_update.SHIPPED_FILE) == box.shipped
        assert INCOMING not in os.listdir(box.state)

    def test_a_copy_staged_for_this_version_is_the_baseline(self, box):
        """Whatever config.yaml holds by then: here the merge is already in
        it, which is where a stop after the live write leaves it."""
        (box.state / INCOMING).write_bytes(
            box.shipped.encode("utf-8"))
        (box.state / INCOMING_VERSION).write_bytes(
            b"0.3.0")
        _set_scalar(str(box.live), "max_output_tokens", 31337)
        box.run()
        assert _read(box.state / config_update.SHIPPED_FILE) == box.shipped

    def test_a_copy_staged_for_another_version_is_not_used(self, box):
        (box.state / INCOMING).write_bytes(
            b"max_output_tokens: 1\n")
        (box.state / INCOMING_VERSION).write_bytes(
            b"0.2.5")
        box.run()
        assert _read(box.state / config_update.SHIPPED_FILE) == box.shipped

    def test_a_copy_with_no_version_beside_it_is_not_used(self, box):
        """The tag is removed before a copy is staged and written after, so
        a copy with none is one that may have been torn."""
        (box.state / INCOMING).write_bytes(
            b"max_output_tokens: 1\n")
        box.run()
        assert _read(box.state / config_update.SHIPPED_FILE) == box.shipped

    def test_a_hand_edit_saved_before_the_retry_is_kept(self, box,
                                                        monkeypatch):
        """Stopped at the live write, then config.yaml edited by hand before
        the next launch. The edit is the user's, not the release's: the
        retry keeps it and does not record it as the baseline, so the update
        after keeps it too."""
        _stopped_at(box, monkeypatch, "config.yaml")
        _set_scalar(str(box.live), "research_format_retries", 7)
        box.run()
        assert _value(box.live, "research_format_retries") == 7
        assert _value(box.live, "max_output_tokens") == 31337
        assert _read(box.state / config_update.SHIPPED_FILE) == box.shipped
        _then_another_update(box)
        assert _value(box.live, "research_format_retries") == 7
        assert _value(box.live, "max_output_tokens") == 31337


class TestTheOtherSavesAreWholeToo:
    """Rule 5's last clause, on the three saves outside the merge. The
    mirror is saved at every ordinary launch and at the end of every
    session, and a torn one fails every merge after it: rule 1 keeps it from
    being refreshed while the version is stale, so nothing repairs it."""

    @pytest.fixture
    def steady(self, box):
        """`box` once its update has gone through, with a new edit since."""
        assert box.run().action == "updated"
        _set_scalar(str(box.live), "research_format_retries", 7)
        return box

    def test_the_launch_that_changes_nothing(self, steady, monkeypatch):
        yours = steady.state / "yours.yaml"
        before = yours.read_bytes()
        with _disk_fills_writing(monkeypatch, "yours.yaml"):
            assert steady.run().action == "failed"
        assert yours.read_bytes() == before
        assert _writing(steady.state) == []

    def test_the_end_of_a_session(self, steady, monkeypatch):
        yours = steady.state / "yours.yaml"
        before = yours.read_bytes()
        with _disk_fills_writing(monkeypatch, "yours.yaml"):
            report = config_update.mirror(state=str(steady.state),
                                          live=str(steady.live))
        assert report.action == "failed"
        assert yours.read_bytes() == before
        assert _writing(steady.state) == []

    def test_the_first_launch(self, tmp_path, monkeypatch):
        """Adoption heals itself -- `version` is written last, so a stop
        adopts again at the next launch -- and is held to the same rule so
        that the rule has no exception."""
        root = tmp_path / "package"
        root.mkdir()
        live = root / "config.yaml"
        shutil.copyfile(config_schema.CONFIG_PATH, live)
        (root / "package.json").write_text(json.dumps({"version": "0.2.0"}),
                                           encoding="utf-8")
        monkeypatch.setattr(config_schema, "CONFIG_PATH", str(live))
        monkeypatch.setattr(config_update, "LIVE", str(live))
        monkeypatch.setattr(config_update, "CONFIG_HOME",
                            str(tmp_path / "config-home"))
        state = tmp_path / "state"
        with _disk_fills_writing(monkeypatch, "shipped.yaml"):
            report = config_update.reconcile(state=str(state), live=str(live),
                                             first_run=True)
        assert report.action == "failed"
        assert not (state / "shipped.yaml").exists()
        assert _writing(state) == []
        assert config_update.reconcile(state=str(state), live=str(live),
                                       first_run=True).action == "adopted"
        assert (state / "shipped.yaml").read_bytes() == live.read_bytes()


class TestAMergeThatFindsTheFileChanged:
    """UC2 in the launcher: another writer saves config.yaml while the merge
    is validating its candidate."""

    def _saved_meanwhile(self, box, patch):
        real = config_update._validates

        def and_meanwhile(text, live):
            problem = real(text, live)
            if _value(box.live, "research_format_retries") != 9:
                _set_scalar(str(box.live), "research_format_retries", 9)
            return problem

        patch.setattr(config_update, "_validates", and_meanwhile)

    def test_it_writes_nothing_over_the_other_save(self, box, monkeypatch):
        self._saved_meanwhile(box, monkeypatch)
        report = box.run()
        assert report.action == "failed"
        assert _value(box.live, "research_format_retries") == 9
        assert _value(box.live, "max_output_tokens") == 32000, (
            "the merge wrote over a file saved after it read it")
        assert _read(box.state / config_update.VERSION_FILE) == "0.2.0"

    def test_the_next_launch_merges_onto_it(self, box, monkeypatch):
        with monkeypatch.context() as patch:
            self._saved_meanwhile(box, patch)
            box.run()
        assert box.run().action == "updated"
        assert _value(box.live, "research_format_retries") == 9
        assert _value(box.live, "max_output_tokens") == 31337
        assert _value(box.live, "max_steps") == 55
        assert _read(box.state / config_update.SHIPPED_FILE) == box.shipped


# ---------------------------------------------------------------------------
# ---- UC1 and UC2: a /config change and the file it was built from ---------
# ---------------------------------------------------------------------------

@pytest.fixture
def copy(tmp_path, monkeypatch):
    target = tmp_path / "config.yaml"
    shutil.copyfile(config_schema.CONFIG_PATH, target)
    monkeypatch.setattr(config_schema, "CONFIG_PATH", str(target))
    config_edit.forget_document()
    yield target
    config_edit.forget_document()


def _bare_app():
    """`tests/test_tui.py`'s `_bare_app`: a slash-command handler touches the
    transcript, `_busy`, `push_screen` and nothing else."""
    app = VenastineApp.__new__(VenastineApp)
    recorder = SimpleNamespace(systems=[], errors=[])
    recorder.write_system = recorder.systems.append
    recorder.write_error = recorder.errors.append
    app._transcript_widget = recorder
    app._busy_state = False
    app._pending_restart = None
    app._research_is_running = lambda: False
    app.push_screen = MagicMock()
    app.restart_for_config = MagicMock()
    app.provider_name = "ANTHROPIC"
    app.model = "test-model"
    return app


def _confirm(app):
    """Answer the confirmation `/config` opened, as the person would."""
    screen, decided = app.push_screen.call_args[0]
    assert screen._title == "Change shell_approval_mode?"
    decided(True)


class TestAConfirmationThatWaited:
    """UC1, through `/config` and the confirmation's own callback."""

    def test_a_hand_edit_saved_meanwhile_is_kept(self, copy):
        app = _bare_app()
        _cmd_config(app, "shell_approval_mode never")
        _set_scalar(str(copy), "research_format_retries", 7)
        _confirm(app)
        assert _value(copy, "shell_approval_mode") == "never"
        assert _value(copy, "research_format_retries") == 7, (
            "the confirmation wrote the document read when it opened")
        assert any("the other edit is kept" in line
                   for line in app._transcript.systems)
        assert app.push_screen.call_args[0][0]._title == "Restart now?"

    def test_when_the_key_itself_moved_nothing_is_written(self, copy):
        app = _bare_app()
        _cmd_config(app, "shell_approval_mode never")
        _set_scalar(str(copy), "shell_approval_mode", "contained")
        before = _read(copy)
        _confirm(app)
        assert _read(copy) == before
        said = " ".join(app._transcript.errors)
        assert "shell_approval_mode" in said and "contained" in said
        assert "Nothing written" in said
        assert app.push_screen.call_count == 1, (
            "a restart was offered for a write that did not happen")

    def test_a_hand_edit_the_change_no_longer_fits_is_left_alone(self, copy):
        app = _bare_app()
        _cmd_config(app, "shell_approval_mode never")
        _set_scalar(str(copy), "max_output_tokens", -5)
        before = _read(copy)
        _confirm(app)
        assert _read(copy) == before
        said = " ".join(app._transcript.errors)
        assert "changed while this was waiting" in said
        assert "Nothing written" in said
        assert app.push_screen.call_count == 1

    def test_an_unchanged_file_is_written_as_it_was_proposed(self, copy):
        app = _bare_app()
        _cmd_config(app, "shell_approval_mode never")
        _confirm(app)
        assert _value(copy, "shell_approval_mode") == "never"
        assert not app._transcript.errors
        assert not any("other edit" in line
                       for line in app._transcript.systems)


def _saved_during_validation(patch, path):
    """Hand-edit `path` once, while `propose` validates its candidate."""
    real = config_edit._validate_candidate
    done = []

    def and_meanwhile(candidate, name, value):
        real(candidate, name, value)
        if not done:
            done.append(name)
            _set_scalar(str(path), "research_format_retries", 7)

    patch.setattr(config_edit, "_validate_candidate", and_meanwhile)


class TestEveryWriterChecks:
    """UC2. The other two writers, and the check itself."""

    def test_an_ordinary_key_is_written_onto_an_edit_saved_meanwhile(
            self, copy, monkeypatch):
        """No modal, but a window all the same: validating the whole
        document runs the loader on a candidate file."""
        _saved_during_validation(monkeypatch, copy)
        app = _bare_app()
        _cmd_config(app, "max_output_tokens 18000")
        assert _value(copy, "max_output_tokens") == 18000
        assert _value(copy, "research_format_retries") == 7

    def test_the_hosted_unlock_keeps_an_edit_saved_meanwhile(
            self, copy, monkeypatch):
        _saved_during_validation(monkeypatch, copy)
        assert single_user.unlock_config(), "nothing was unlocked"
        for name, value in single_user.UNLOCKED.items():
            assert config_edit.file_value(name) == value, name
        assert _value(copy, "research_format_retries") == 7

    def test_a_save_between_the_check_and_the_rename_writes_nothing(
            self, copy, monkeypatch):
        """The write's own check, after `commit` has read the file: the
        save lands while the new text is being put in its temp file."""
        real = tempfile.mkstemp

        def and_meanwhile(*args, **kwargs):
            made = real(*args, **kwargs)
            if kwargs.get("suffix") == ".writing.yaml":
                _set_scalar(str(copy), "research_format_retries", 7)
            return made

        monkeypatch.setattr(tempfile, "mkstemp", and_meanwhile)
        app = _bare_app()
        _cmd_config(app, "max_output_tokens 18000")
        assert _value(copy, "research_format_retries") == 7
        assert _value(copy, "max_output_tokens") == 32000
        assert ("changed as this change was being written"
                in " ".join(app._transcript.errors))
        assert _writing(copy.parent) == []
        app.push_screen.assert_not_called()

    def test_the_check_cannot_be_left_out(self, copy):
        with pytest.raises(TypeError):
            config_edit.write("max_output_tokens: 1\n")

    def test_a_file_saved_since_is_not_replaced(self, copy):
        proposal = config_edit.propose("max_output_tokens", 18000)
        _set_scalar(str(copy), "research_format_retries", 7)
        before = _read(copy)
        with pytest.raises(config_edit.ConfigChanged):
            config_edit.write(proposal.text, proposal.newline,
                              expected=proposal.base)
        assert _read(copy) == before
        assert _writing(copy.parent) == []

    def test_a_changed_newline_is_a_change(self, copy):
        proposal = config_edit.propose("max_output_tokens", 18000)
        other = "\n" if proposal.newline == "\r\n" else "\r\n"
        _write(copy, proposal.base.replace("\n", other))
        with pytest.raises(config_edit.ConfigChanged):
            config_edit.write(proposal.text, proposal.newline,
                              expected=proposal.base)
