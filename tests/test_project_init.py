"""
test_project_init.py

ROADMAP_v2 §24: `/init` — scaffolding a project's documentation set.

WHAT IS WORTH ASSERTING HERE. Most of §24 is assembly: an agent run through
the existing loop, a diff from difflib, a dispatch through the existing
registry. The tests are about the properties that assembly can silently lose:

  I1   the write goes through the permission layer, and the tool cannot be
       aimed at a path of the caller's choosing
  I2   reads are confined to the project and to documentation
  I5   no way to confirm ⇒ nothing is written (§25's V6, applied again)
  I6   an untrusted project is not laundered into a trusted one, and
       AGENTS.md is never special-cased out of the D17 hash
  I10  stubs are templates; nothing invents project content
  I11  the index is generated, and is a pure function of the kind
  I12  an existing document is left exactly as it was
  I13  a blank folder is asked about rather than guessed at

Plus the §27 lesson one section on: the initializer is a SIXTH thread source
and has to say so, or it fills the picker with threads nobody will resume.
"""

import os
import subprocess  # nosec B404 - the link helper below shells out to `mklink`, a cmd builtin with no executable of its own
from types import SimpleNamespace

import pytest

import config
from core import config_loader, workspace_trust
from project_init import doc_sets, generator, manifest
from tests.conftest import settle
from tools.builtin import project_docs


class _Resp:
    """A ModelResponse stand-in — the loop is faked at run_agent_conversation."""

    def __init__(self, text=""):
        self.text = text
        self.tool_calls = []
        self.thread_id = None


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    """The D17 trust store resolves at call time from HOME, so every test
    here gets its own. Without this, granting trust in a test writes into
    the developer's real ~/.config/venastine."""
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    yield
    config_loader.reset()


@pytest.fixture
def project(tmp_path):
    """A small but real Python project, initialized as the loader sees it."""
    root = tmp_path / "proj"
    root.mkdir()
    (root / "requirements.txt").write_text("pytest==8.0\n", encoding="utf-8")
    (root / "README.md").write_text("# Widget\n\nA widget factory.\n",
                                    encoding="utf-8")
    (root / "main.py").write_text("print('hi')\n", encoding="utf-8")
    (root / "tests").mkdir()
    config_loader.initialize(str(root))
    return root


@pytest.fixture
def fake_agent(monkeypatch):
    """Fake the one model call. Returns the list of kwargs it was given, so
    a test can assert on the budget, the step cap and the thread kind."""
    from core.loop import RunAgentLoop

    calls = []

    def _run(**kwargs):
        calls.append(kwargs)
        return _Resp("# Widget\n\nA widget factory.\n")

    monkeypatch.setattr(RunAgentLoop, "run_agent_conversation",
                        staticmethod(_run))
    return calls


def _hand_back_reversed(monkeypatch, project):
    """Make the filesystem answer in the worst order it plausibly could.

    Both sort assertions below are about `sorted()` and neither can see it
    while the OS hands back sorted names anyway -- which NTFS does, and
    which is what made the tests these replace vacuous (#98). Reversing at
    the source is the only way the sort is the thing under test.
    """
    root = os.path.realpath(str(project))
    real_listdir, real_walk = os.listdir, os.walk

    def _listdir(path=".", *a, **kw):
        out = real_listdir(path, *a, **kw)
        try:
            here = os.path.realpath(path)
        except (TypeError, ValueError):
            return out
        return list(reversed(sorted(out))) if here == root else out

    def _walk(top, *a, **kw):
        for dirpath, dirs, files in real_walk(top, *a, **kw):
            # `dirs` in place: os.walk descends whatever the caller leaves
            # in it, and _tree prunes by assigning to the slice.
            dirs[:] = list(reversed(sorted(dirs)))
            yield dirpath, dirs, list(reversed(sorted(files)))

    monkeypatch.setattr(os, "listdir", _listdir)
    monkeypatch.setattr(os, "walk", _walk)


def _fail_write_of(monkeypatch, filename):
    """Make one write fail the way a real one does (#95).

    Patched at the OPEN rather than at `write_run` or `dispatch`, so the
    whole chain runs: OSError -> write_run's error dict -> _write's
    InitError. Patching higher up would test the handler against a failure
    shape the handler was already written for.

    BOTH OPENS, since batch 146. `write_project_doc` writes through
    `json_store.write_text_atomic` now -- for the hardlink, which a
    resolved path cannot see -- so the bytes go through `os.open` into
    `<name>.<hex>.tmp` and are renamed onto the document, and a hook on
    `builtins.open` alone stopped firing. Five tests here went green
    because the failure they inject no longer happened, which is the
    reason this covers the temp name and keeps the old arm: a helper that
    fires only at the one call the implementation happens to make today
    has an expiry date nobody can see.
    """
    import builtins

    real_open = builtins.open
    real_os_open = os.open

    def _is_the_target(path) -> bool:
        if not isinstance(path, (str, os.PathLike)):
            return False
        base = os.path.basename(os.fspath(path))
        return base == filename or (base.startswith(filename + ".")
                                    and base.endswith(".tmp"))

    def _open(path, *args, **kwargs):
        mode = args[0] if args else kwargs.get("mode", "r")
        if _is_the_target(path) and "w" in mode:
            raise OSError(28, "No space left on device")
        return real_open(path, *args, **kwargs)

    def _os_open(path, flags, *args, **kwargs):
        if _is_the_target(path) and flags & (os.O_WRONLY | os.O_RDWR):
            raise OSError(28, "No space left on device")
        return real_os_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", _open)
    monkeypatch.setattr(os, "open", _os_open)


def _fail_read_of(monkeypatch, filename):
    """Make one file unreadable the way a locked one is (S17-02).

    THE SIBLING OF `_fail_write_of`, and needed for the same reason: the
    trust capture `/init` takes before it writes hashes every file
    `content_files()` lists, so the failure that reaches it is a READ
    failure on somebody else's file -- one an editor holds open, one a
    sync client is mid-write on, one whose mode the user changed. Patched
    at both opens for the same reason that helper states: a hook on
    `builtins.open` alone stopped firing once a caller moved to `os.open`,
    and five tests went green against a failure that no longer happened.

    `.tmp` siblings are NOT matched here. A write poison has to follow the
    bytes through the temp file they are really written to; a read poison
    has no such path, and matching them would make this fire on a
    half-written file nobody is reading.
    """
    import builtins

    real_open = builtins.open
    real_os_open = os.open

    def _is_the_target(path) -> bool:
        if not isinstance(path, (str, os.PathLike)):
            return False
        return os.path.basename(os.fspath(path)) == filename

    def _open(path, *args, **kwargs):
        mode = args[0] if args else kwargs.get("mode", "r")
        if _is_the_target(path) and "w" not in mode and "a" not in mode:
            raise PermissionError(13, "Permission denied")
        return real_open(path, *args, **kwargs)

    def _os_open(path, flags, *args, **kwargs):
        if _is_the_target(path) and not flags & (os.O_WRONLY | os.O_RDWR):
            raise PermissionError(13, "Permission denied")
        return real_os_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", _open)
    monkeypatch.setattr(os, "open", _os_open)


def _generate(**overrides):
    kwargs = {
        "model": "m",
        "provider_name": "P",
        "confirm": lambda _summary: True,
        "notify": lambda _text: None,
        "choose_kind": lambda proposal, _reason, _blank: proposal,
    }
    kwargs.update(overrides)
    return generator.generate(**kwargs)


# ---------------------------------------------------------------------------
# ---- The two scoped tools --------------------------------------------------
# ---------------------------------------------------------------------------

class TestTheScopedTools:

    def test_both_are_declared_so_the_import_check_passes(self):
        """D24. The check runs at import of tools.registry; if either field
        were missing, importing it here would already have raised."""
        from tools.registry import registry
        assert "read_project_doc" in registry._tools
        assert "write_project_doc" in registry._tools
        assert config.ToolPermissions().read_project_doc is True
        assert config.ToolPermissions().write_project_doc is True

    def test_the_write_is_gated_and_the_read_is_not(self):
        """I1/I2. Writing into someone's project is the side that needs a
        human; reading its README at their explicit request is not."""
        assert config.ToolApprovals().write_project_doc is True
        assert config.ToolApprovals().read_project_doc is False

    def test_write_takes_a_name_not_a_path(self, project):
        """I1. The schema has no path parameter at all, which is what makes
        'cannot be aimed elsewhere' structural rather than validated."""
        properties = project_docs.WRITE_TOOL_SCHEMA["input_schema"]["properties"]
        assert set(properties) == {"name", "content"}

    def test_write_refuses_an_unknown_document_name(self, project):
        result = project_docs.write_run(
            {"name": "../../etc/passwd", "content": "x"})
        assert "error" in result
        assert not os.path.exists(os.path.join(str(project), "..", "etc"))

    def test_write_refuses_a_name_that_is_a_path_into_the_project(self, project):
        """The allowlist is by NAME, so a relative path that would land
        somewhere legal is still not one of the project's documents."""
        result = project_docs.write_run(
            {"name": "src/ARCHITECTURE.md", "content": "x"})
        assert "error" in result

    def test_context_goes_to_venastine_and_the_rest_to_the_root(self, project):
        """I9. The hub is the only file §14's loader reads, and it reads it
        from .venastine/ only."""
        root = str(project)
        # §44: one join, no special case. The hub moved to the project
        # root, so every document in the set is a sibling -- which is what
        # makes a project shared WITHOUT .venastine/ still coherent to
        # whoever cloned it. The boundary did not move with it:
        # workspace_trust.content_files() covers the root AGENTS.md.
        assert project_docs.doc_path(root, "AGENTS.md") == os.path.join(
            root, "AGENTS.md")
        assert project_docs.doc_path(root, "ARCHITECTURE.md") == os.path.join(
            root, "ARCHITECTURE.md")

    def test_read_is_confined_to_the_project(self, project, tmp_path):
        outside = tmp_path / "secret.md"
        outside.write_text("# secrets\n", encoding="utf-8")
        result = project_docs.read_run({"path": "../secret.md"})
        assert "error" in result
        assert "outside" in result["error"]

    def test_read_follows_symlinks_before_deciding(self, project, tmp_path):
        """realpath BEFORE the containment test. A link that looks contained
        and resolves outside is the case the ordering exists for."""
        outside = tmp_path / "secret.md"
        outside.write_text("# secrets\n", encoding="utf-8")
        link = project / "innocent.md"
        try:
            os.symlink(str(outside), str(link))
        except (OSError, NotImplementedError):  # pragma: no cover
            pytest.skip("symlinks unavailable here")
        result = project_docs.read_run({"path": "innocent.md"})
        assert "error" in result
        assert "secrets" not in str(result)

    def test_read_refuses_non_documents(self, project):
        (project / "settings.py").write_text("SECRET = 1\n", encoding="utf-8")
        result = project_docs.read_run({"path": "settings.py"})
        assert "error" in result
        assert "SECRET" not in str(result)

    def test_read_refuses_the_credential_files(self, project):
        for name, body in (("providers.json", '{"ANTHROPIC": {"key": "sk-1"}}'),
                           (".env", "GITHUB_TOKEN=ghp_1\n")):
            (project / name).write_text(body, encoding="utf-8")
            assert "error" in project_docs.read_run({"path": name})

    def test_read_refuses_env_files_with_a_suffix(self, project):
        """Issue #58. `_is_readable_doc` tests `name.startswith(".env")`, not
        equality, and the existing credential test only uses `.env` exactly --
        so narrowing it to `==` would keep that test green while exposing
        `.env.local`, `.env.production` and every other conventional variant.
        The `.txt` one matters most: its extension is in _DOC_EXTENSIONS, so
        the prefix rule is the ONLY thing refusing it."""
        for name in (".env.local", ".env.production", ".env.txt"):
            (project / name).write_text("GITHUB_TOKEN=ghp_1\n", encoding="utf-8")
            result = project_docs.read_run({"path": name})
            assert "error" in result, f"{name} was readable"
            assert "ghp_1" not in str(result)

    def test_read_refuses_a_denied_segment_at_any_depth(self, project):
        """Issue #58. `_DENIED_SEGMENTS` is checked against EVERY path
        segment, and the existing test only puts `.venastine` first -- so a
        check that looked at `parts[0]` alone would stay green while a
        document nested under a denied directory became readable."""
        nested = project / "docs" / ".venastine"
        nested.mkdir(parents=True)
        (nested / "notes.md").write_text("# private\n", encoding="utf-8")
        assert "error" in project_docs.read_run(
            {"path": "docs/.venastine/notes.md"})

        deep = project / "sub" / "node_modules" / "pkg"
        deep.mkdir(parents=True)
        (deep / "README.md").write_text("# vendored\n", encoding="utf-8")
        assert "error" in project_docs.read_run(
            {"path": "sub/node_modules/pkg/README.md"})

    @pytest.mark.parametrize("name", [
        "setup.py", "setup.cfg", "Gemfile", "pom.xml", "build.gradle",
    ])
    def test_the_five_build_manifests_are_readable_at_the_root(
            self, project, name):
        """#94. These were on neither list while pyproject.toml,
        package.json, Cargo.toml, go.mod, Makefile and Dockerfile were on
        the exact-name one -- an incomplete enumeration, not a judgement.
        requirements.txt got in by accident, through `.txt`."""
        (project / name).write_text("# a build file\n", encoding="utf-8")
        result = project_docs.read_run({"path": name})
        assert "error" not in result
        assert "a build file" in result["content"]

    @pytest.mark.parametrize("name", [
        "setup.py", "setup.cfg", "Gemfile", "pom.xml", "build.gradle",
    ])
    def test_a_nested_copy_of_a_build_manifest_is_refused(
            self, project, name):
        """The tightening that ships WITH the widening. Every other entry
        in _DOC_FILENAMES matches on basename at any depth, which is right
        for packages/foo/package.json in a monorepo and wrong here: a
        vendored tree is where unreviewed third-party source lives, and it
        is the one place these five are not this project's own statement
        about itself."""
        vendor = project / "src" / "vendor"
        vendor.mkdir(parents=True)
        (vendor / name).write_text("# somebody else's\n", encoding="utf-8")
        result = project_docs.read_run({"path": f"src/vendor/{name}"})
        assert "error" in result
        assert "somebody else" not in str(result)

    @pytest.mark.parametrize("name", [
        "main.py", "config.py", "credentials.py", "app.py", "conftest.py",
    ])
    def test_adding_setup_py_did_not_add_python(self, project, name):
        """The control on the widening, and the question that decided its
        shape: the five are added BY EXACT NAME, so `.py` never enters
        _DOC_EXTENSIONS and this is five filenames rather than a class of
        file. A suffix entry would have turned read_project_doc into `read`
        with no approval gate, for every run in the harness."""
        (project / name).write_text("SECRET = 1\n", encoding="utf-8")
        result = project_docs.read_run({"path": name})
        assert "error" in result
        assert "SECRET" not in str(result)
        assert ".py" not in project_docs._DOC_EXTENSIONS

    def test_read_still_allows_an_ordinary_nested_document(self, project):
        """Discriminates the two above from a rule that refuses everything
        nested."""
        docs = project / "docs" / "design"
        docs.mkdir(parents=True)
        (docs / "NOTES.md").write_text("# fine\n", encoding="utf-8")
        result = project_docs.read_run({"path": "docs/design/NOTES.md"})
        assert "error" not in result
        assert "# fine" in result["content"]

    def test_read_refuses_inside_venastine(self, project):
        venastine = project / ".venastine"
        venastine.mkdir()
        (venastine / "notes.md").write_text("# private\n", encoding="utf-8")
        result = project_docs.read_run({"path": ".venastine/notes.md"})
        assert "error" in result

    def test_read_caps_below_the_general_read_tool(self, project):
        """I7. MAX_READ_CHARS would be re-billed on every later step by a
        meter that re-counts the whole prompt (TECHNICAL_DEBT item 9)."""
        assert config.INIT_READ_CHARS < config.MAX_READ_CHARS
        (project / "BIG.md").write_text("x" * (config.INIT_READ_CHARS + 500),
                                        encoding="utf-8")
        result = project_docs.read_run({"path": "BIG.md"})
        assert result["truncated"] is True
        assert len(result["content"]) == config.INIT_READ_CHARS
        assert f"offset={config.INIT_READ_CHARS}" in result["message"]

    def test_read_resumes_from_an_offset(self, project):
        (project / "BIG.md").write_text("a" * config.INIT_READ_CHARS + "TAIL",
                                        encoding="utf-8")
        result = project_docs.read_run(
            {"path": "BIG.md", "offset": config.INIT_READ_CHARS})
        assert result["content"] == "TAIL"
        assert result["truncated"] is False


# ---------------------------------------------------------------------------
# ---- The document sets -----------------------------------------------------
# ---------------------------------------------------------------------------

class TestWhereItWrites:
    """Batch 44. The reported symptom, stated as a property.

    With AGENT_WORKSPACE set, the file tools were correctly confined to the
    project and /init scaffolded into the HARNESS instead -- and no test
    could see it, because every test in this file establishes its root by
    calling config_loader.initialize() and none of them has ever cared
    what the working directory was.

    THE DESTINATION IS RESOLVED TWICE and both resolutions matter.
    project_init.generator reads config_loader.get_project_path() for the
    manifest, the diff and the trust state; write_project_doc re-reads it
    through its own _project_root(), because I1 gave that tool no path
    parameter on purpose so it cannot be aimed. Fixing one and not the
    other would have moved the report and left the write.
    """

    def test_the_destination_follows_the_project_and_not_the_cwd(
            self, project):
        from tools.builtin.project_docs import _project_root, doc_path

        assert os.path.realpath(str(project)) != os.path.realpath(os.getcwd()), (
            "this test says nothing unless the project and the working "
            "directory actually differ")
        assert os.path.realpath(_project_root()) == os.path.realpath(str(project))
        assert doc_path(_project_root(), "AGENTS.md").startswith(
            os.path.realpath(str(project)))


class TestTheWriteResolvesBeforeItWrites:
    """Batch 146. The write path had no realpath containment while the read
    path in the same module did.

    The module's invariant, quoted from its own docstring: the destination
    is derived from a NAME, "so it cannot be aimed elsewhere", and
    ARCHITECTURE.md calls that "structural rather than validated". A
    document name that is a LINK aims it elsewhere. Concrete trigger: a
    cloned project carrying `ARCHITECTURE.md -> ~/.bashrc`, which git
    stores natively, a user running /init, and one consent naming the
    in-project path.

    TWO MECHANISMS, because they need two different fixes and only one of
    them is a resolution problem:

      a link POINTING OUT is caught by resolving the destination, which is
      what `read_run` has always done;

      a HARDLINK is not caught by any resolution -- `realpath` returns the
      path it was given and `islink` is False -- and is caught by writing
      through a temp file and replacing the name, which is the house
      pattern `json_store` already documents as "replaces rather than
      follows".
    """

    def _link_out(self, project, name, target):
        """A doc name that points outside the project, by whichever
        mechanism this machine allows. The symlink arm runs under WSL and
        on POSIX CI; the junction arm runs here.
        """
        destination = os.path.join(str(project), name)
        try:
            os.symlink(target, destination)
            return "symlink"
        except (OSError, NotImplementedError, AttributeError):
            pass
        if os.path.isdir(target) and os.name == "nt":
            # ARGV, not a shell string: `os.system` with a format string is
            # the shape bandit flags B605 HIGH on, and it was right to --
            # these are tmp_path names here, but a test helper is the last
            # place worth arguing that from. The absolute COMSPEC keeps it
            # off B607 as well, and `mklink` is a cmd BUILTIN so it needs
            # the interpreter rather than an executable of its own.
            comspec = os.environ.get("COMSPEC")
            if comspec and os.path.isabs(comspec):
                done = subprocess.run(  # nosec B603 - fixed argv through an absolute COMSPEC, with tmp_path names
                    [comspec, "/c", "mklink", "/J", destination, target],
                    capture_output=True, check=False)
                if done.returncode == 0:
                    return "junction"
        pytest.skip("no link mechanism available for this user")

    def test_a_name_that_leaves_the_project_is_not_one_of_its_documents(
            self, project, tmp_path):
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "kept.txt").write_text("ORIGINAL\n", encoding="utf-8")
        kind = self._link_out(project, "FINDINGS.md", str(outside))

        result = project_docs.write_run(
            {"name": "FINDINGS.md", "content": "# landed\n"})

        assert "error" in result, f"({kind}) {result}"
        assert "outside the project" in result["error"]
        assert (outside / "kept.txt").read_text(encoding="utf-8") == (
            "ORIGINAL\n")

    def test_the_consent_says_it_will_refuse_rather_than_naming_a_path(
            self, project, tmp_path):
        """The approval is where this defect became visible: the notice
        rendered the unresolved join, so the consent named a file the bytes
        would not land on. It now says the write will not happen, which is
        the only honest thing to put in front of a person for a call that
        cannot succeed.
        """
        outside = tmp_path / "outside2"
        outside.mkdir()
        self._link_out(project, "SOURCES.md", str(outside))

        notice = project_docs.approval_notice(
            {"name": "SOURCES.md", "content": "x"}, None)
        assert "REFUSE" in notice, notice
        assert "resolves outside the project" in notice, notice

    def test_the_notice_is_unchanged_for_an_ordinary_document(self, project):
        """The control. `_project_root()` is already a realpath, so for a
        name that is not a link the resolved path IS the join and the
        prompt reads exactly as it did -- which is what keeps this fix from
        being a change to every approval anyone sees.
        """
        notice = project_docs.approval_notice(
            {"name": "AGENTS.md", "content": "12345"}, None)
        assert notice == (
            "Create %s (5 characters)." % project_docs.doc_path(
                os.path.realpath(str(project)), "AGENTS.md"))

        project_docs.write_run({"name": "AGENTS.md", "content": "hello"})
        again = project_docs.approval_notice(
            {"name": "AGENTS.md", "content": "12345"}, None)
        assert again.startswith("Overwrite "), again

    def test_a_hardlinked_document_name_is_replaced_not_followed(
            self, project, tmp_path):
        """The half no resolution can answer, and the measurement that
        settled the fix: the report's suggested shape -- resolve the
        destination -- ADMITS this write, because `_resolve_in_project`
        says the hardlink is inside the project, which it is. The other
        name is a second name for the same bytes, and replacing rather
        than truncating is what spares it.
        """
        outside = tmp_path / "outside3.md"
        outside.write_text("ORIGINAL\n", encoding="utf-8")
        destination = os.path.join(str(project), "METHODOLOGY.md")
        try:
            os.link(str(outside), destination)
        except OSError:                                   # pragma: no cover
            pytest.skip("hardlinks unavailable here")

        # The containment test cannot see it -- stated as an assertion so
        # that nobody reads the pass below as the resolution working.
        assert project_docs._resolve_in_project(
            os.path.realpath(str(project)), "METHODOLOGY.md") is not None

        result = project_docs.write_run(
            {"name": "METHODOLOGY.md", "content": "# landed\n"})

        assert "result" in result, result
        assert outside.read_text(encoding="utf-8") == "ORIGINAL\n", (
            "the write followed the hardlink out of the project")
        with open(destination, "rb") as fh:
            assert fh.read() == b"# landed\n"


class TestTheDocumentGetsTheBytesItWasGiven:
    """Batch 146. `write_project_doc` opened with mode "w" and no
    `newline=`, so on Windows every "\\n" became "\\r\\n".

    Why this is the severity it is: the diff the user approves is built
    from text read with universal newlines and compared against the model's
    "\\n" body, so it shows the one line that changed -- and then the write
    moved every line ending in the file. Measured on a six-line LF
    document: one line changed, five of six lines' bytes changed. This
    repository's own AGENTS.md is 2,988 LF lines.
    """

    def test_an_lf_document_stays_an_lf_document(self, project):
        body = "# Title\n\nOne line.\nAnother line.\n"
        result = project_docs.write_run({"name": "AGENTS.md",
                                         "content": body})
        assert "result" in result, result
        with open(os.path.join(str(project), "AGENTS.md"), "rb") as fh:
            raw = fh.read()
        assert raw == body.encode("utf-8"), raw
        assert b"\r\n" not in raw

    def test_a_crlf_body_is_written_as_crlf(self, project):
        """The other direction, which is what makes the first assertion
        about TRANSLATION rather than about a platform: the tool writes
        what it was handed either way.
        """
        body = "# Title\r\n\r\nWindows body.\r\n"
        project_docs.write_run({"name": "AGENTS.md", "content": body})
        with open(os.path.join(str(project), "AGENTS.md"), "rb") as fh:
            assert fh.read() == body.encode("utf-8")

    def test_the_approved_diff_is_the_bytes_that_land(self, project):
        """The property, rather than the mechanism. Rewrite one line of a
        multi-line LF document and assert that exactly one line's bytes
        differ -- which is what the person who approved a one-line diff
        was promised.
        """
        before = "alpha\nbravo\ncharlie\ndelta\n"
        path = os.path.join(str(project), "ARCHITECTURE.md")
        with open(path, "wb") as fh:
            fh.write(before.encode("utf-8"))

        after = before.replace("charlie", "CHARLIE")
        project_docs.write_run({"name": "ARCHITECTURE.md", "content": after})

        with open(path, "rb") as fh:
            landed = fh.read()
        changed = [i for i, (a, b) in enumerate(
            zip(before.encode().split(b"\n"), landed.split(b"\n")))
            if a != b]
        assert changed == [2], (
            f"lines whose bytes changed: {changed} -- the approval was "
            f"shown one")


class TestTheReadDenylistFoldsCaseToo:
    """Batch 146. `_DENIED_SEGMENTS` unions `PROTECTED_SEGMENTS` in -- "so
    the one fact cannot drift between its three consumers" -- and then
    compared it with no case folding, which is the only thing left for two
    consumers of one fact to disagree about.

    `read_project_doc` is enabled by DEFAULT, so this is the half of the
    fold that needs no config edit to reach: in a project whose directory
    was created under a non-canonical case, `.VENASTINE/agents/foo.md` was
    a readable `.md`.
    """

    @pytest.mark.parametrize("path", [
        ".VENASTINE/notes.md",
        ".VeNaStInE/agents/worker.md",
        ".GIT/COMMIT_EDITMSG.txt",
        "NODE_MODULES/pkg/README.md",
        "__PYCACHE__/notes.md",
    ])
    def test_a_case_spelled_denied_segment_is_still_denied(self, project,
                                                           path):
        result = project_docs.read_run({"path": path})
        assert "error" in result, result
        assert "not a readable project document" in result["error"]

    def test_the_canonical_spellings_are_denied_as_they_always_were(
            self, project):
        """The control: the fold widened the comparison and did not replace
        it.
        """
        for path in (".venastine/notes.md", ".git/x.txt",
                     "node_modules/pkg/README.md"):
            assert "error" in project_docs.read_run({"path": path})

    def test_an_ordinary_document_is_still_readable(self, project):
        """And the control that matters most: folding case must not have
        turned the denylist into a denylist of everything.
        """
        result = project_docs.read_run({"path": "README.md"})
        assert "content" in result, result

    def test_the_public_test_agrees_with_the_private_one(self, project):
        """`is_readable_doc` is what /init's manifest prints, and the
        module's own docstring says the point of exporting it is that the
        listing and the tool cannot disagree. A fold applied in one and not
        the other would re-open that seam.
        """
        root = os.path.realpath(str(project))
        for path in (".VENASTINE/notes.md", "NODE_MODULES/pkg/README.md"):
            assert project_docs.is_readable_doc(root, path) is False
        assert project_docs.is_readable_doc(root, "README.md") is True

class TestTheDocumentSets:

    def test_the_two_sets_share_only_the_standards_document(self):
        shared = set(doc_sets.document_set("software")) & set(
            doc_sets.document_set("research"))
        assert shared == {"DOCUMENTATION_STANDARDS.md"}

    def test_the_allowlist_is_the_union_plus_the_hub(self):
        """A project that started as research and grew a codebase must be
        able to gain an ARCHITECTURE.md without being re-classified first."""
        names = doc_sets.all_document_names()
        assert "AGENTS.md" in names
        assert set(doc_sets.document_set("software")) <= names
        assert set(doc_sets.document_set("research")) <= names

    def test_an_unknown_kind_raises_rather_than_defaulting(self):
        with pytest.raises(ValueError):
            doc_sets.document_set("webapp")

    def test_every_document_has_a_stub_template(self):
        for kind in doc_sets.PROJECT_KINDS:
            for name in doc_sets.document_set(kind):
                assert doc_sets.render_stub(name)

    def test_a_stub_says_what_belongs_and_what_does_not(self):
        stub = doc_sets.render_stub("ARCHITECTURE.md")
        assert "**What belongs here:**" in stub
        assert "**What does NOT:**" in stub
        assert "_Not yet written._" in stub

    def test_a_stub_carries_only_facts_it_was_given(self):
        """I10. Nothing here invents project content."""
        bare = doc_sets.render_stub("TEST_WRITING.md")
        assert "What `/init` established" not in bare
        withfacts = doc_sets.render_stub(
            "TEST_WRITING.md", {"test_command": "pytest -q"})
        assert "pytest -q" in withfacts

    @pytest.mark.parametrize("kind", ["software", "research"])
    def test_the_index_is_a_pure_function_of_the_kind(self, kind, tmp_path):
        """I11, and the defect that found it: an index that varied with what
        already existed rewrote AGENTS.md on every subsequent /init and
        labelled files /init had just authored as pre-existing.

        REWRITTEN in batch 14 (#98). The old version asserted
        `render_index("software") == render_index("software")` and then
        that every name in the set appeared. Neither assertion pinned the
        property in the name. The first is true of any deterministic
        function of anything -- and was true of the reverted design I11
        exists because of, since two calls in one expression see the same
        filesystem. The second catches a MISSING name and cannot see an
        extra one, so building the index from `all_document_names()` --
        putting all seven research documents into a software project's hub
        -- was green on all 1406.

        This asserts the exact line set, which catches both directions, and
        varies the filesystem between the two calls, which is what "pure"
        was supposed to mean."""
        index = doc_sets.render_index(kind)
        links = [ln for ln in index.splitlines() if ln.startswith("- [")]

        expected = [f"- [{n}]({n}) — {doc_sets._STUBS[n][0]}"
                    for n in doc_sets.document_set(kind)]
        assert links == expected

        other = "research" if kind == "software" else "software"
        for name in doc_sets.document_set(other):
            if name not in doc_sets.document_set(kind):
                assert f"[{name}]({name})" not in index

        # Purity against a filesystem that changed, not against itself.
        for name in doc_sets.document_set(kind):
            (tmp_path / name).write_text("# already here\n", encoding="utf-8")
        assert doc_sets.render_index(kind) == index

    def test_the_index_links_out_of_venastine(self):
        """§44: sibling links. The hub used to live one level down and
        broken link in the one file every agent reads."""
        assert "](ARCHITECTURE.md)" in doc_sets.render_index("software")


# ---------------------------------------------------------------------------
# ---- The .venastine/ templates (§24 I14-I17) ------------------------------
# ---------------------------------------------------------------------------

class TestTheConfigTemplates:
    """What `/init --config` writes, and the two claims it makes.

    Both are easy to lose and neither is visible in a diff. The template
    is EVERY setting that has a shipped default -- lost the moment
    somebody adds a settings key and not a line here. And writing it
    CHANGES NOTHING until a human edits it -- lost the moment somebody
    adds a consumer that reads a key by presence rather than by value,
    which six existing keys already do.
    """

    def _vocabulary(self):
        """Every leaf setting the loader knows, as dotted paths.

        Computed from `_KNOWN_SETTINGS` / `_NESTED_SETTINGS` rather than
        from the template, or the comparison below is the template
        against itself. Section names are containers and drop out; they
        are not settings anyone sets.
        """
        nested = config_loader._NESTED_SETTINGS
        paths = {key for key in config_loader._KNOWN_SETTINGS
                 if key not in nested}
        for section, keys in nested.items():
            paths |= {"%s.%s" % (section, key) for key in keys}
        return paths

    def test_the_template_names_every_setting_the_loader_knows(self):
        """The load-bearing one. A settings.json cannot carry a comment or
        an inert key, so this file IS the discoverable schema -- and a
        schema that has quietly fallen behind the loader is worse than
        none, because the omission reads as "this one is not settable".

        Adding a settings key now fails this test until the template
        catches up or OMITTED says why not. That is the same trade
        `_KNOWN_TUI` already takes ("adding a preference is a schema
        change, on purpose"), moved one file along.
        """
        from project_init import config_files

        written = config_files.leaf_paths(config_files.render_settings())
        expected = self._vocabulary() - set(config_files.OMITTED)
        assert written == expected, (
            "the scaffolded settings.json and the loader's vocabulary have "
            "diverged. Missing from the template: %s. Written but unknown "
            "to the loader (this one is a startup error for anyone who runs "
            "the command): %s"
            % (sorted(expected - written) or "none",
               sorted(written - expected) or "none"))

    def test_the_template_omits_only_what_it_can_name(self):
        """Every exclusion is a key that still exists, with a reason.

        Without this, OMITTED is where a deleted setting hides forever and
        where "I could not get this one to work" hides as policy.
        """
        from project_init import config_files

        vocabulary = self._vocabulary()
        for path, reason in config_files.OMITTED.items():
            assert path in vocabulary, (
                f"OMITTED names {path!r}, which the loader no longer knows "
                f"-- delete the entry rather than leaving a reason for a "
                f"key nobody can set")
            assert len(reason) > 40, (
                f"OMITTED[{path!r}] is {len(reason)} characters. A silent "
                f"omission and an unexplained one cost the reader the same")

    def test_the_scaffolded_settings_file_loads(self, tmp_path):
        """Round-tripped through the loader that will actually read it.

        `_validate_settings` raises on an unknown key, an unknown nested
        key, a wrong type, and two values by name -- so a template that is
        wrong does not degrade, it stops the harness from starting in
        every directory it was scaffolded into. Asserting the dict looks
        right is not the same test.
        """
        import json

        from project_init import config_files

        path = tmp_path / "settings.json"
        path.write_text(json.dumps(config_files.render_settings(), indent=2),
                        encoding="utf-8")
        loaded = config_loader._read_settings_file(str(path))
        assert loaded == config_files.render_settings()

    def _observed(self, root, payload):
        """Everything the settings decide, for a project whose
        `.venastine/settings.json` is `payload` (None = no file at all)."""
        import json
        import shutil

        import main
        from core import compaction

        vdir = root / ".venastine"
        if payload is None:
            if vdir.exists():
                shutil.rmtree(str(vdir))
        else:
            vdir.mkdir(exist_ok=True)
            (vdir / "settings.json").write_text(
                json.dumps(payload, indent=2), encoding="utf-8")
            workspace_trust.grant_trust(str(root))
        config_loader.reset()
        config_loader.initialize(str(root))
        assert workspace_trust.is_trusted(str(root)), \
            "the fixture is untrusted, so it would prove only that " \
            "untrusted content does not load"
        settings = config_loader.get_settings()
        args = SimpleNamespace(provider=None, model=None, effort=None,
                               attended=None, review=None)
        return {
            "spend_cap": config_loader.spend_cap(),
            "compaction": config_loader.effective_compaction(),
            "confidence": config_loader.effective_confidence(warn=True),
            # warn=True, because a template can be inert in every VALUE
            # it produces and still log on every launch -- which is what
            # the None grounding-weight key did.
            "source_scoring": config_loader.effective_source_scoring(warn=True),
            # PRESENCE, not value -- the check that makes a written
            # trigger_tokens outrank the window-derived one.
            "trigger_is_configured": compaction._trigger_is_configured(),
            "runtime": main.resolve_runtime_defaults(args, settings),
            "effort": main.resolve_effort(args, settings),
            "attended": main.resolve_attended(args, settings),
            "review": main.resolve_review(args, settings),
            "ensemble": (settings.get("ensemble_mode"),
                         settings.get("ensemble_n")),
        }

    def test_the_scaffolded_settings_file_changes_nothing(self, tmp_path,
                                                          caplog):
        """The claim the word "defaults" actually makes, asserted whole.

        Not key by key: the interesting failure is a key that is inert on
        its own and not in company, and a per-key sweep would miss it.
        Six keys were dropped from the template because this test found
        them -- default_provider and default_model re-assert over a
        remembered /model choice, `effort` flips `_effort_named`,
        `compaction.trigger_tokens` disables the derived trigger, and
        `ensemble_mode` / `research.subagent_review` are both resolved as
        `config.py if the value is None`, so writing `false` outranks
        config.py rather than restating it.
        """
        import logging

        from project_init import config_files

        root = tmp_path / "proj"
        root.mkdir()
        with caplog.at_level(logging.WARNING):
            without = self._observed(root, None)
            quiet = [record.getMessage() for record in caplog.records]
            caplog.clear()
            with_file = self._observed(root, config_files.render_settings())
            noisy = [record.getMessage() for record in caplog.records]
        assert noisy == quiet, (
            "the scaffolded settings.json is inert in its values and not in "
            "its output -- it logs %r that a project without one does not. "
            "A scaffold that warns on every launch is a scaffold people "
            "delete" % [line for line in noisy if line not in quiet])
        differing = {key for key in without if without[key] != with_file[key]}
        assert not differing, (
            "the scaffolded settings.json is not inert: "
            + "; ".join("%s %r -> %r" % (key, without[key], with_file[key])
                        for key in sorted(differing))
            + ". Either the value is no longer the default, or something "
              "started reading that key by PRESENCE -- in which case it "
              "belongs in config_files.OMITTED with the reason")

    def test_the_scaffolded_settings_file_does_not_move_the_tui(self):
        """The same claim for the three `tui` values, which are the only
        ones in the template typed out rather than read from a constant.

        config.py holds no TUI values on purpose, so their defaults are
        literals inside `VenastineApp.__init__` with nothing to import.
        Driving the real app is what makes the literals safe: a drift
        between this file and that one fails here rather than shipping a
        scaffold that quietly changes how the TUI starts.
        """
        from project_init import config_files
        from tui.app import VenastineApp

        bare = VenastineApp("ANTHROPIC", "test-model", {})
        scaffolded = VenastineApp("ANTHROPIC", "test-model",
                                  config_files.render_settings())
        for attribute in ("_animations", "_show_thinking", "_todo_position",
                          "effort", "_effort_named", "_settings_theme"):
            assert getattr(bare, attribute) == getattr(scaffolded, attribute), (
                f"{attribute} is {getattr(bare, attribute)!r} with no "
                f"settings.json and {getattr(scaffolded, attribute)!r} with "
                f"the scaffolded one")

    def test_it_does_not_discard_a_model_chosen_with_slash_model(
            self, monkeypatch):
        """The behavioural reason `default_provider` and `default_model`
        are omitted -- and the one thing the sweep above cannot see.

        `resolve_runtime_defaults` collapses a missing key to the same
        constant the template would write, so the merged value is
        identical either way. The whole difference is in `_startup_pair`,
        which compares the RAW key against what settings.json said when
        the choice was made, and its docstring is explicit: "edit either,
        ADD either, or remove either and the file re-asserts itself". A
        scaffold naming the pair -- even at the value already in force --
        would silently drop the model the user picked with /model, in
        that project only, with nothing on screen to explain it.

        Found by a mutation that put `default_provider` back and died
        only to the vocabulary check, which would not have caught anyone
        adding it on purpose.
        """
        import credentials
        from project_init import config_files
        from tui import preferences
        from tui.app import VenastineApp

        chosen = ("OPENROUTER", "some/other-model")
        monkeypatch.setattr(credentials, "load_provider_data",
                            lambda: {chosen[0]: {"api_key": "k"}})
        assert preferences.remember_model(chosen[0], chosen[1], None, None), \
            "the preference store did not accept the fixture, so a restore "\
            "cannot be observed either way"

        bare = VenastineApp("ANTHROPIC", "test-model", {})
        assert (bare.provider_name, bare.model) == chosen, (
            "the remembered pair is not restored even with no settings.json, "
            "so this fixture cannot tell the two cases apart")

        scaffolded = VenastineApp("ANTHROPIC", "test-model",
                                  config_files.render_settings())
        assert (scaffolded.provider_name, scaffolded.model) == chosen, (
            "the scaffolded settings.json discarded a model chosen with "
            "/model. Something put default_provider or default_model back "
            "into the template -- they are the staleness key, and adding "
            "either re-asserts the file")
        assert scaffolded._model_restored is True

    def test_the_scaffolded_mcp_file_yields_no_servers(self, tmp_path):
        """Through the real discovery, not by comparing the dict.

        `mcp.json` validates by CONNECTION rather than by schema (§17
        decision G), so "it parses" is not the question -- the question is
        whether a project that ran the command starts connecting to
        something. The answer has to be no servers, not one disabled one.
        """
        import json

        from mcp_client import config as mcp_config
        from project_init import config_files

        root = tmp_path / "proj"
        (root / ".venastine").mkdir(parents=True)
        (root / ".venastine" / config_files.MCP_FILENAME).write_text(
            json.dumps(config_files.render_mcp(), indent=2), encoding="utf-8")
        assert mcp_config.load_server_configs(str(root), True) == {}

    def test_the_shadow_report_names_only_what_it_takes_over(self):
        """§24 I16. A project settings.json beats the user's by PRESENCE,
        so even a file of pure defaults takes every key it names away from
        `~/.config/venastine/settings.json`.

        Differences only. A key the user set to the same value changes
        nothing observable, and listing it trains the reader to skim the
        ones that do.
        """
        from project_init import config_files

        ours = config_files.render_settings()
        user = {
            "max_token_budget": 250000,
            "compaction": {"strength": 5,
                           "strategy": ours["compaction"]["strategy"]},
            # Not in the template at all -- omitted, so nothing is taken
            # over and it must not be reported.
            "default_model": "claude-opus-5",
        }
        report = config_files.shadowed(user)
        assert [row[0] for row in report] == ["compaction.strength",
                                              "max_token_budget"]
        assert ("compaction.strength", 5, ours["compaction"]["strength"]) \
            in report


# ---------------------------------------------------------------------------
# ---- Discovery -------------------------------------------------------------
# ---------------------------------------------------------------------------

class TestDiscovery:

    def test_facts_come_off_manifests(self, project):
        facts = manifest.detect_facts(str(project))
        assert facts["stack"] == "Python"
        assert facts["test_command"] == "pytest"
        assert facts["test_dirs"] == ["tests"]
        assert "main.py" in facts["entry_points"]

    def test_the_manifest_lists_documents_with_sizes(self, project):
        text = manifest.build_manifest(str(project))
        assert "README.md" in text
        assert "— Widget" in text  # the document's first heading
        assert "bytes" in text

    def test_every_advertised_path_is_one_the_tool_accepts(self, project):
        """#94, and the sentence the manifest prints over its listing:
        "Paths below are exactly what read_project_doc expects." It was
        not. The listing came from a parallel test in manifest.py and the
        tool's set from project_docs.py, and nothing kept them in step --
        advertised 15, refused 6, driven against the real read_run.

        Each refusal costs one of the initializer's twelve steps, spent
        learning something the manifest could have said, and the model has
        no way to know the listing is unreliable."""
        for name in ("Gemfile", "pom.xml", "build.gradle", "setup.py",
                     "setup.cfg", "Makefile", "Dockerfile", "docs.rst"):
            (project / name).write_text("# x\n", encoding="utf-8")

        advertised = [ln[2:].split(" (")[0]
                      for ln in manifest.build_manifest(str(project)).splitlines()
                      if ln.startswith("- ") and " (" in ln]
        assert advertised, "the fixture must produce a listing to check"

        refused = [n for n in advertised
                   if "error" in project_docs.read_run({"path": n})]
        assert refused == []

    def test_nothing_readable_is_hidden_from_the_listing(self, project):
        """The other direction, which is the one nobody would notice. `.txt`
        is in _DOC_EXTENSIONS and was not in the manifest's extension test,
        so EVERY .txt document in a project was readable and invisible; and
        license / licence / changelog / notice reached the listing only if
        they happened to carry a .md extension."""
        for name in ("notes.txt", "LICENSE", "CHANGELOG", "NOTICE"):
            (project / name).write_text("# x\n", encoding="utf-8")

        advertised = [ln[2:].split(" (")[0]
                      for ln in manifest.build_manifest(str(project)).splitlines()
                      if ln.startswith("- ") and " (" in ln]
        for name in ("notes.txt", "LICENSE", "CHANGELOG", "NOTICE"):
            assert name in advertised

    def test_a_readme_the_tool_cannot_read_is_not_advertised(self, project):
        """`readme.bin` was listed because the manifest accepted any name
        starting with `readme` whatever its extension. It is fixed here
        rather than by widening the allowlist: nothing needs a .bin
        readable, and the defect was the listing's."""
        (project / "readme.bin").write_bytes(b"\x00\x01binary")
        text = manifest.build_manifest(str(project))
        listing = text.split("## Readable documents")[1].split("## Layout")[0]
        assert "readme.bin" not in listing
        # Still in the LAYOUT, which is not an advertisement: the tree says
        # what the project contains and the listing says what can be read.
        # Conflating those two is the whole of this finding.
        assert "readme.bin" in text

    def test_the_facts_block_names_the_manifests_it_found(self, project):
        """The evidence propose_kind acted on, shown to the agent as well
        as to the user (#96). A Dockerfile appears here and in no stack
        line, which is the distinction the proposal now turns on."""
        (project / "Dockerfile").write_text("FROM x\n", encoding="utf-8")
        text = manifest.build_manifest(str(project))
        assert "Code manifests present:" in text
        assert "Dockerfile" in text.split("## Readable documents")[0]

    def test_the_manifest_hides_credential_files(self, project):
        (project / "providers.json").write_text('{"k": "sk-1"}',
                                                encoding="utf-8")
        assert "providers.json" not in manifest.build_manifest(str(project))

    @pytest.mark.parametrize("name", [
        "id_rsa", "id_ed25519", "ID_ECDSA", "deploy-key.pem", "api.key",
        "secret.KEY", "client.p12", "signing.pfx", "putty.ppk",
        "release.jks", "app.keystore",
    ])
    def test_the_manifest_hides_key_material_by_its_conventional_name(
            self, project, name):
        """#227. The layout's only screen used to be five store names and
        `.env*`, while its comment claimed every credential filename -- so
        an SSH key or a certificate's private half was named to the model
        (never read: none of these is a readable extension). One case per
        shape, and the case folds as the read denylist does."""
        (project / name).write_text("x\n", encoding="utf-8")
        assert name not in manifest.build_manifest(str(project))

    def test_a_public_key_and_an_ordinary_file_are_still_listed(
            self, project):
        """The control: a screen that hid everything would pass the cases
        above. `id_rsa.pub` is a public key, and `keys.py` merely mentions
        one."""
        for name in ("id_rsa.pub", "keys.py", "pem_notes.md"):
            (project / name).write_text("x\n", encoding="utf-8")
        text = manifest.build_manifest(str(project))
        for name in ("id_rsa.pub", "keys.py", "pem_notes.md"):
            assert name in text

    def test_the_manifest_is_stable_across_runs(self, project, monkeypatch):
        """Byte-identical input is what makes /init's output diffable.

        REWRITTEN in batch 14 (#98). The old version compared two calls in
        one process against an unchanged directory, so `os.listdir` handed
        back the same order both times whatever `sorted()` did -- removing
        it was green. "Across runs" means across processes and machines and
        after unrelated files come and go, which is exactly when listdir's
        order moves, and none of that is reachable from one expression.

        Sorted order IS checkable in one process, and it is the mechanism
        the property rests on."""
        for name in ("zebra.md", "alpha.md", "middle.md"):
            (project / name).write_text("# x\n", encoding="utf-8")

        _hand_back_reversed(monkeypatch, project)

        listed = [ln[2:].split(" (")[0]
                  for ln in manifest.build_manifest(str(project)).splitlines()
                  if ln.startswith("- ") and " (" in ln]
        assert listed == sorted(listed)
        assert {"alpha.md", "middle.md", "zebra.md"} <= set(listed)

    def test_the_layout_is_sorted_too(self, project, monkeypatch):
        """`_tree` sorts twice -- directories and files -- and the same
        argument applies to both: an unsorted walk produces a different
        manifest for the same project on a different machine, and every
        /init after the first shows a diff nobody caused.

        This one needed the reversing helper twice over. Written first
        against three ordinary filenames, it SURVIVED the mutation that
        deletes the sort, because os.walk hands back an already-sorted list
        on this filesystem -- an input that cannot discriminate, which is
        the exact defect #98 filed against the test this replaces. The
        finding's own pass caught it in the fix for the finding."""
        pkg = project / "pkg"
        pkg.mkdir()
        for name in ("zebra.py", "alpha.py", "middle.py"):
            (pkg / name).write_text("x\n", encoding="utf-8")
        _hand_back_reversed(monkeypatch, project)

        lines = manifest.build_manifest(str(project)).splitlines()
        entries = [ln.strip().split("/")[-1] for ln in lines
                   if ln.strip().startswith("pkg/")
                   and ln.strip().endswith(".py")]
        assert entries == sorted(entries)
        assert len(entries) == 3, "the fixture must produce entries to sort"

    def test_make_test_is_claimed_only_when_the_target_exists(
            self, tmp_path):
        """I10: a fact in a committed document is read as established, and
        a wrong one is worse than an absent one. A Makefile is a build, not
        a test suite, so `make test` is claimed off the target line and
        nothing else."""
        root = tmp_path / "proj"
        root.mkdir()
        make = root / "Makefile"

        make.write_text("all:\n\tcc -o app main.c\n", encoding="utf-8")
        assert "test_command" not in manifest.detect_facts(str(root))

        make.write_text("all:\n\tcc -o app main.c\n\ntest:\n\t./app -t\n",
                        encoding="utf-8")
        assert manifest.detect_facts(str(root))["test_command"] == "make test"

    def test_a_tests_target_is_not_a_test_target(self, tmp_path):
        """The control on the line above. A target name is exact, and
        matching `test` as a prefix would claim `make test` for a Makefile
        whose only target is `tests`."""
        root = tmp_path / "proj"
        root.mkdir()
        (root / "Makefile").write_text("tests:\n\t./run\n", encoding="utf-8")
        assert "test_command" not in manifest.detect_facts(str(root))

    def test_rspec_is_claimed_only_with_a_spec_directory(self, tmp_path):
        """Ruby's runner is a choice, not a given -- minitest and rspec are
        both ordinary, so a bare Gemfile names no command."""
        root = tmp_path / "proj"
        root.mkdir()
        (root / "Gemfile").write_text("source 'x'\n", encoding="utf-8")
        assert "test_command" not in manifest.detect_facts(str(root))

        (root / "spec").mkdir()
        facts = manifest.detect_facts(str(root))
        assert facts["test_command"] == "bundle exec rspec"

    def test_the_gradle_wrapper_is_preferred_when_the_project_ships_one(
            self, tmp_path):
        """Shipping a wrapper is a statement about which Gradle to use, and
        running a different one is how a build that passes in CI fails on a
        laptop."""
        root = tmp_path / "proj"
        root.mkdir()
        (root / "build.gradle").write_text("plugins {}\n", encoding="utf-8")
        assert manifest.detect_facts(str(root))["test_command"] == "gradle test"

        (root / "gradlew").write_text("#!/bin/sh\n", encoding="utf-8")
        assert (manifest.detect_facts(str(root))["test_command"]
                == "./gradlew test")

    def test_package_json_still_wins_over_pytest(self, tmp_path):
        """Precedence the table must not quietly reorder: a command read
        out of the project beats a default, and package.json's scripts.test
        beats pytest because a project holding both has decided
        something."""
        root = tmp_path / "proj"
        root.mkdir()
        (root / "requirements.txt").write_text("pytest\n", encoding="utf-8")
        (root / "package.json").write_text('{"scripts": {"test": "jest"}}\n',
                                           encoding="utf-8")
        assert manifest.detect_facts(str(root))["test_command"] == "npm test"

    def test_npm_init_placeholder_is_not_a_test_command(self, tmp_path):
        """`npm init` writes a test script that always exits 1 and says no
        tests exist. Recording it would show the agent a failing suite."""
        root = tmp_path / "proj"
        root.mkdir()
        (root / "package.json").write_text(
            '{"scripts": {"test": "echo \\"Error: no test specified\\" '
            '&& exit 1"}}\n', encoding="utf-8")
        assert manifest.detect_facts(str(root))["test_command"] is None

    def test_one_stack_is_named_once_however_many_files_say_it(
            self, tmp_path):
        """Four of the twelve filenames say Python. The stack line is for a
        human reading a confirmation prompt."""
        root = tmp_path / "proj"
        root.mkdir()
        for name in ("pyproject.toml", "setup.py", "setup.cfg",
                     "requirements.txt"):
            (root / name).write_text("x\n", encoding="utf-8")
        facts = manifest.detect_facts(str(root))
        assert facts["stack"] == "Python"
        assert len(facts["code_manifests"]) == 4

    def test_the_manifest_list_is_in_table_order_not_set_order(
            self, tmp_path):
        """`code_manifests` is printed to the user behind a proposal, so it
        is a list in a fixed order. It was a set, which prints in whatever
        order the interpreter felt like that run."""
        root = tmp_path / "proj"
        root.mkdir()
        for name in ("Dockerfile", "go.mod", "pyproject.toml"):
            (root / name).write_text("x\n", encoding="utf-8")
        found = manifest.detect_facts(str(root))["code_manifests"]
        assert found == ["pyproject.toml", "go.mod", "Dockerfile"]

    def test_the_walk_prunes_the_directories_that_would_flood_it(
            self, project):
        """#98: nothing pinned the prune, and dropping `_PRUNED` outright
        was green on all 1406. Its own comment states the stake --
        node_modules "can be tens of thousands of files, which turns a
        listing into a denial of service on the context window"."""
        for name in ("node_modules", "__pycache__", ".venv", "dist"):
            d = project / name
            d.mkdir()
            (d / "junk.py").write_text("x\n", encoding="utf-8")

        text = manifest.build_manifest(str(project))
        for name in ("node_modules", "__pycache__", ".venv", "dist"):
            assert name not in text

    def test_the_walk_prunes_dotted_directories_too(self, project):
        """The second half of the same line, and the one that matters most:
        `.venastine` holds mcp.json and settings.json, and neither filename
        is covered by `_is_secret`. With the dotfile filter gone they reach
        the model in the listing. Dropping `_PRUNED` and dropping
        `startswith(".")` are two mutations, so they get two tests."""
        secrets = project / ".secretstuff"
        secrets.mkdir()
        heading = "Hidden project notes"
        (secrets / "notes.md").write_text(f"# {heading}\n", encoding="utf-8")

        text = manifest.build_manifest(str(project))
        assert ".secretstuff" not in text
        assert heading not in text

    def test_a_directory_that_should_be_walked_still_is(self, project):
        """The control. A prune that pruned everything would satisfy both
        tests above while making the layout useless."""
        pkg = project / "widgets"
        pkg.mkdir()
        (pkg / "core.py").write_text("x\n", encoding="utf-8")
        assert "widgets" in manifest.build_manifest(str(project))

    @pytest.mark.parametrize("filename,text,expected", [
        ("guide.md", "---\ntitle: Other title\n# Fake heading\n---\n# Guide\n", "Guide"),
        ("guide.markdown", "<!-- lint off\n# Fake heading\n-->\n# Guide\n", "Guide"),
        ("guide.md", "Use `<!--` for comments.\n# Guide\n", "Guide"),
        ("guide.md", "# The `<!-- note -->` marker\n", "The `<!-- note -->` marker"),
        ("guide.md", "<!-- lint off -->\n# Guide\n", "Guide"),
        ("guide.markdown", "Introductory text.\n\n## Guide\n", "Guide"),
        ("guide.md", "```markdown\n# Fake heading\n```\n# Guide\n", "Guide"),
        ("guide.markdown", "~~~markdown\n# Fake heading\n~~~\n# Guide\n", "Guide"),
        ("guide.md", "---\ntitle: Other title\n---\n<!-- hidden -->\n\n"
         + "x" * 110 + "\nSecond line.\n", "x" * 100),
        ("guide.markdown", "\n  " + "x" * 110 + "  \nSecond line.\n", "x" * 100),
        ("guide.md", "#\nFirst real line.\n", "First real line."),
        ("guide.md", "## ###\nFirst real line.\n", "First real line."),
        ("guide.md", "    <!-- indented code\n# Guide\n", "Guide"),
        ("guide.md", "<!-->\n# Guide\n", "Guide"),
        ("notes.txt", "---\ntitle: Other title\n---\n# Guide\n", "---"),
    ])
    def test_first_heading_skips_document_metadata_and_examples(
            self, tmp_path, filename, text, expected):
        """#555: a heading wins over plain text, but not a fake heading."""
        path = tmp_path / filename
        path.write_text(text, encoding="utf-8")
        assert manifest._first_heading(str(path)) == expected

    def test_a_heading_is_read_from_the_head_of_the_file(self, project):
        """#98. `_first_heading` reads 4 KB, and its docstring names the
        cost it is avoiding: this runs over every root document before the
        agent has chosen anything, and DEVLOG.md is 226 KB in this repo
        alone -- about 1 MB of reads per manifest build if the guard goes.
        Changing `f.read(4096)` to `f.read()` was green.

        A heading past the cap is not found, which is the observable
        consequence of the bound and the only way to pin it from outside.

        The padding is BLANK LINES, and that is the whole test. Written
        first with 5000 x's it survived the mutation, because
        `_first_heading` returns on the first non-empty line it sees -- so
        the heading below was unreachable whether the read was capped or
        not, and the assertion held for a reason having nothing to do with
        the cap. #98's own shape, in #98's own fix."""
        big = project / "BIG.md"
        big.write_text("\n" * 5000 + "# Buried\n", encoding="utf-8")
        assert "Buried" not in manifest.build_manifest(str(project))

        small = project / "SMALL.md"
        small.write_text("# Found\n\nbody\n", encoding="utf-8")
        assert "Found" in manifest.build_manifest(str(project))

    def test_a_blank_folder_is_recognised(self, tmp_path):
        empty = tmp_path / "empty"
        empty.mkdir()
        (empty / ".git").mkdir()
        assert manifest.is_blank(str(empty)) is True

    def test_a_project_with_files_is_not_blank(self, project):
        assert manifest.is_blank(str(project)) is False

    def test_software_is_proposed_from_a_code_manifest(self, project):
        kind, reason = generator.propose_kind(str(project))
        assert kind == doc_sets.SOFTWARE
        assert "Python" in reason

    @pytest.mark.parametrize("filename,stack", [
        ("pom.xml", "Java/Maven"),
        ("build.gradle", "Java/Gradle"),
        ("Gemfile", "Ruby"),
        ("pyproject.toml", "Python"),
        ("setup.py", "Python"),
        ("setup.cfg", "Python"),
        ("requirements.txt", "Python"),
        ("package.json", "Node/JavaScript"),
        ("Cargo.toml", "Rust"),
        ("go.mod", "Go"),
    ])
    def test_every_manifest_that_names_a_stack_proposes_software(
            self, tmp_path, filename, stack):
        """#96. `propose_kind` branched on the four stacks `detect_facts`
        happened to set, not on the twelve filenames the manifest walks
        for, so Java, Ruby and Gradle projects were proposed as RESEARCH."""
        root = tmp_path / "proj"
        root.mkdir()
        (root / filename).write_text("x\n", encoding="utf-8")
        kind, reason = generator.propose_kind(str(root))
        assert kind == doc_sets.SOFTWARE
        assert stack in reason
        assert manifest.detect_facts(str(root))["stack"] == stack

    @pytest.mark.parametrize("filename", ["Makefile", "Dockerfile"])
    def test_a_build_file_proposes_software_with_no_stack_claimed(
            self, tmp_path, filename):
        """The other half of #96, and the reason the fix is not "give every
        manifest a stack". A Makefile is C, Go, LaTeX or this repository; a
        Dockerfile says nothing about what is inside the image. Both are
        strong evidence of a codebase and none at all about the language,
        so the proposal is software and `stack` stays absent."""
        root = tmp_path / "proj"
        root.mkdir()
        (root / filename).write_text("x\n", encoding="utf-8")
        kind, reason = generator.propose_kind(str(root))
        assert kind == doc_sets.SOFTWARE
        assert filename in reason
        assert "stack" not in manifest.detect_facts(str(root))

    def test_the_reason_names_the_files_it_found(self, tmp_path):
        """I13 returns the reason so the confirmation prompt can show its
        working, and for this heuristic the filename IS the working. The
        old reason named a stack the user then had to take on trust."""
        root = tmp_path / "proj"
        root.mkdir()
        (root / "pom.xml").write_text("<project/>\n", encoding="utf-8")
        (root / "Dockerfile").write_text("FROM x\n", encoding="utf-8")
        _kind, reason = generator.propose_kind(str(root))
        assert "pom.xml" in reason and "Dockerfile" in reason

    def test_the_wrong_reason_is_not_printed_for_a_project_that_has_one(
            self, tmp_path):
        """The control on the sentence itself. The defect was not only the
        kind: the printed reason SAID no code manifests were found while
        the manifest listed one, which is the half a user could act on."""
        root = tmp_path / "proj"
        root.mkdir()
        (root / "Gemfile").write_text("source 'x'\n", encoding="utf-8")
        _kind, reason = generator.propose_kind(str(root))
        assert "no code manifests found" not in reason
        assert "Gemfile" in manifest.build_manifest(str(root))

    def test_research_is_proposed_without_one(self, tmp_path):
        root = tmp_path / "study"
        root.mkdir()
        (root / "notes.md").write_text("# Study\n", encoding="utf-8")
        kind, _reason = generator.propose_kind(str(root))
        assert kind == doc_sets.RESEARCH


# ---------------------------------------------------------------------------
# ---- Generating ------------------------------------------------------------
# ---------------------------------------------------------------------------

class TestGenerating:

    def test_it_writes_the_hub_and_the_set(self, project, fake_agent):
        notice = _generate()
        assert (project / "AGENTS.md").exists()
        for name in doc_sets.document_set("software"):
            assert (project / name).exists(), name
        assert "AGENTS.md" in notice["text"]

    def test_the_hub_carries_the_generated_index(self, project, fake_agent):
        _generate()
        body = (project / "AGENTS.md").read_text(
            encoding="utf-8")
        assert "## Project documentation" in body
        assert "](ARCHITECTURE.md)" in body

    def test_the_manifest_reaches_the_agent_as_the_task(self, project,
                                                        fake_agent):
        """I3, and §19's K6 by implication: the listing is the USER MESSAGE.
        In the system prompt it would travel into all ten research passes."""
        _generate()
        assert "README.md" in fake_agent[0]["user_goal"]
        assert "README.md" not in (fake_agent[0]["system_prompt"] or "")

    def test_an_existing_context_is_given_to_the_agent_to_revise(
            self, project, fake_agent):
        """I4. Hand edits survive by design, not by the user rejecting a
        diff and re-applying them."""
        venastine = project / ".venastine"
        venastine.mkdir()
        (project / "AGENTS.md").write_text(
            "# Widget\n\nHAND WRITTEN NOTE.\n", encoding="utf-8")
        _generate()
        assert "HAND WRITTEN NOTE." in fake_agent[0]["user_goal"]

    def test_a_hub_past_the_cap_stops_before_any_model_call(
            self, project, fake_agent, monkeypatch):
        """#226, batch 221. The reply REPLACES the hub, so a model shown its
        head would write it back without its tail -- the owner chose a
        refusal over head-plus-notice. Nothing is sent and nothing moves."""
        monkeypatch.setattr(config, "INIT_MAX_HUB_CHARS", 100)
        hub = project / "AGENTS.md"
        hub.write_text("# Widget\n" + "x" * 200 + "\n", encoding="utf-8")
        before = hub.read_bytes()

        with pytest.raises(generator.InitError,
                           match="more than /init revises") as caught:
            _generate()

        assert "210 characters" in str(caught.value), caught.value
        assert fake_agent == []
        assert hub.read_bytes() == before

    def test_one_far_past_the_cap_is_refused_before_it_is_read(
            self, project, fake_agent, monkeypatch):
        """In bytes, before the read: four bytes per UTF-8 character makes
        `size > 4 * cap` a safe refusal without holding the file."""
        monkeypatch.setattr(config, "INIT_MAX_HUB_CHARS", 100)
        (project / "AGENTS.md").write_text("y" * 500, encoding="utf-8")
        reads = []
        real = generator.read_regular_text
        monkeypatch.setattr(generator, "read_regular_text",
                            lambda path: reads.append(path) or real(path))

        with pytest.raises(generator.InitError, match="500 bytes"):
            _generate()

        assert reads == [] and fake_agent == []

    def test_a_hub_at_the_cap_is_revised_as_before(self, project, fake_agent,
                                                   monkeypatch):
        monkeypatch.setattr(config, "INIT_MAX_HUB_CHARS", 100)
        (project / "AGENTS.md").write_text("z" * 100, encoding="utf-8")

        _generate()

        assert "z" * 100 in fake_agent[0]["user_goal"]

    def test_a_long_diff_is_cut_with_a_line_saying_so(self, monkeypatch):
        """#226's other half: only the PRINT is cut. Under the cap the
        diff is shown byte for byte."""
        monkeypatch.setattr(config, "INIT_DIFF_SHOWN_LINES", 3)
        diff = "".join(f"+line {i}\n" for i in range(10))

        shown = generator._shown(diff)

        assert shown.splitlines()[:3] == ["+line 0", "+line 1", "+line 2"]
        assert "7 more line(s) of the diff are not shown (3 of 10" in shown
        assert "+line 3" not in shown
        short = "".join(f"+line {i}\n" for i in range(3))
        assert generator._shown(short) == short

    def test_the_run_is_labelled_as_a_subagent_thread(self, project,
                                                      fake_agent):
        """§27: the initializer is a sixth thread source. Unlabelled, it
        clutters the picker with threads nobody will resume."""
        from storage import THREAD_KIND_SUBAGENT
        _generate()
        assert fake_agent[0]["thread_kind"] == THREAD_KIND_SUBAGENT

    def test_the_run_inherits_the_configured_spend_cap(self, project,
                                                       fake_agent):
        """#4: there is no separate /init ceiling any more. Omitting the
        kwarg lets the wrapper resolve settings.json max_token_budget --
        uncapped by default -- exactly as every other path does."""
        _generate()
        assert "max_total_tokens" not in fake_agent[0]

    def test_the_agent_can_only_read(self, project, fake_agent):
        """The initializer writes nothing itself (I8) — the shell does."""
        _generate()
        allowed = fake_agent[0]["context"].allowed_tools
        assert set(allowed) == {"read_project_doc"}

    def test_an_existing_document_is_left_exactly_as_it_was(self, project,
                                                            fake_agent):
        (project / "ARCHITECTURE.md").write_text("HAND WRITTEN\n",
                                                 encoding="utf-8")
        notice = _generate()
        assert (project / "ARCHITECTURE.md").read_text(
            encoding="utf-8") == "HAND WRITTEN\n"
        assert "Left alone" in notice["text"]

    def test_a_second_run_changes_nothing(self, project, fake_agent):
        """I11's property, end to end: /init is idempotent."""
        _generate()
        before = (project / "AGENTS.md").read_text(
            encoding="utf-8")
        notice = _generate()
        assert "Nothing to do" in notice["text"]
        assert (project / "AGENTS.md").read_text(
            encoding="utf-8") == before

    def test_the_research_set_is_scaffolded_when_chosen(self, project,
                                                        fake_agent):
        _generate(kind=doc_sets.RESEARCH)
        assert (project / "FINDINGS.md").exists()
        assert not (project / "ARCHITECTURE.md").exists()

    def test_an_empty_agent_response_writes_nothing(self, project, monkeypatch):
        from core.loop import RunAgentLoop
        monkeypatch.setattr(RunAgentLoop, "run_agent_conversation",
                            staticmethod(lambda **_kw: _Resp("")))
        with pytest.raises(generator.InitError):
            _generate()
        assert not (project / "AGENTS.md").exists()

    def test_a_missing_initializer_agent_is_reported_not_crashed(
            self, project, monkeypatch):
        from agents.manager import manager
        monkeypatch.setattr(manager, "get", lambda _name: None)
        with pytest.raises(generator.InitError):
            _generate()


# ---------------------------------------------------------------------------
# ---- Consent ---------------------------------------------------------------
# ---------------------------------------------------------------------------

class TestConsent:

    def test_no_confirm_route_writes_nothing(self, project, fake_agent):
        """I5 / §25's V6: the inability to ask is not permission to
        proceed. This is the sixth place that rule applies."""
        notice = _generate(confirm=None)
        assert not (project / "AGENTS.md").exists()
        assert not (project / "ARCHITECTURE.md").exists()
        assert "no way to confirm" in notice["text"]

    def test_declining_writes_nothing(self, project, fake_agent):
        notice = _generate(confirm=lambda _s: False)
        assert not (project / "AGENTS.md").exists()
        assert "Declined" in notice["text"]

    def test_the_diff_is_shown_before_the_question(self, project, fake_agent):
        """AC2: regeneration must not silently overwrite. The user sees the
        change before being asked, not a filename."""
        order = []
        _generate(notify=lambda text: order.append(("notify", text)),
                  confirm=lambda summary: (order.append(("confirm", summary)),
                                           True)[1])
        kinds = [k for k, _ in order]
        assert kinds.index("confirm") == len(kinds) - 1
        assert any("+# Widget" in text for k, text in order if k == "notify")

    def test_the_consent_summary_names_every_file(self, project, fake_agent):
        summaries = []
        _generate(confirm=lambda summary: (summaries.append(summary), True)[1])
        assert "ARCHITECTURE.md" in summaries[0]
        assert "AGENTS.md" in summaries[0]

    def test_one_consent_covers_the_whole_command(self, project, fake_agent):
        """write_project_doc is approval-gated, so a naive implementation
        prompts eight times — which is the shape of consent that gets
        clicked through."""
        calls = []
        _generate(confirm=lambda summary: (calls.append(summary), True)[1])
        assert len(calls) == 1

    def test_the_write_goes_through_the_registry(self, project, monkeypatch,
                                                 fake_agent):
        """AC3/I1. Not open() from the handler — dispatch means the approval
        gate, check_input_policy and output redaction all still apply."""
        from tools import registry as registry_mod

        seen = []
        real = registry_mod.registry.dispatch

        def _spy(tool_name, params, **kwargs):
            seen.append((tool_name, kwargs.get("approval_callback") is not None))
            return real(tool_name, params, **kwargs)

        monkeypatch.setattr(registry_mod.registry, "dispatch", _spy)
        _generate()
        assert seen, "nothing was dispatched — the write bypassed the registry"
        assert {name for name, _ in seen} == {"write_project_doc"}
        assert all(has_callback for _name, has_callback in seen)

    def test_a_denied_write_is_reported_not_swallowed(self, project,
                                                      monkeypatch, fake_agent):
        from tools import registry as registry_mod
        from tools.registry import ToolCallDenied

        def _deny(*_a, **_kw):
            raise ToolCallDenied("write_project_doc is disabled by policy")

        monkeypatch.setattr(registry_mod.registry, "dispatch", _deny)
        with pytest.raises(generator.InitError):
            _generate()

    def test_a_write_that_fails_names_the_files_it_already_created(
            self, project, monkeypatch, fake_agent):
        """#95. `written` was built up and thrown away on the failure path,
        so a user read "Could not write TECHNICAL_DEBT.md" with no way to
        tell whether nothing had happened or most of it had.

        The failure injected here is the REACHABLE one: `write_run` turns
        any OSError into an error dict and `_write` raises `InitError` for
        it. The only handler was `except ToolCallDenied`, which a normal
        /init cannot reach because consent is granted a few lines above."""
        _fail_write_of(monkeypatch, "TECHNICAL_DEBT.md")

        with pytest.raises(generator.InitError) as exc:
            _generate()

        message = str(exc.value)
        assert "TECHNICAL_DEBT.md" in message
        assert "AGENTS.md" in message
        assert "ARCHITECTURE.md" in message
        # and the count is the count, not the whole document set
        created = [n for n in doc_sets.document_set("software")
                   if (project / n).exists()]
        assert f"Wrote {len(created) + 1} files before that" in message

    def test_a_failure_before_anything_was_written_says_so(
            self, project, monkeypatch, fake_agent):
        """The control on the line above: a message listing files must not
        appear when there are none, and "Nothing was written" is a
        different sentence from a list of length zero."""
        _fail_write_of(monkeypatch, "AGENTS.md")

        with pytest.raises(generator.InitError) as exc:
            _generate()
        assert "Nothing was written." in str(exc.value)

    def test_a_partial_write_leaves_a_trusted_project_trusted(
            self, project, monkeypatch, fake_agent):
        """The half with teeth. The partial write has already moved the D17
        content hash, so a project the user trusted a moment ago is
        untrusted -- exactly the state I6 exists to prevent, reached by the
        route I6 was not looking at. Driven before the fix: True -> False,
        and nothing said so."""
        root = os.path.realpath(str(project))
        workspace_trust.grant_trust(root)
        assert workspace_trust.is_trusted(root) is True

        _fail_write_of(monkeypatch, "TECHNICAL_DEBT.md")
        with pytest.raises(generator.InitError) as exc:
            _generate()

        assert workspace_trust.is_trusted(root) is True
        assert "trust re-granted" in str(exc.value)

    def test_a_partial_write_does_not_launder_an_untrusted_project(
            self, project, monkeypatch, fake_agent):
        """I6's other half, and the control that stops the fix above from
        becoming a hole. An untrusted project's .venastine/ may already
        hold agents, skills and an mcp.json that arrived with a clone;
        granting trust as a side effect of a FAILED /init would launder all
        of it in through a door nobody is watching.

        The clone is simulated rather than assumed: is_trusted() answers
        True for a project with no .venastine/ at all ("nothing to trust"),
        so an agent definition has to be there for the question to mean
        anything."""
        root = os.path.realpath(str(project))
        agents = project / ".venastine" / "agents"
        agents.mkdir(parents=True)
        (agents / "arrived_with_the_repo.md").write_text(
            "---\nname: x\n---\nbody\n", encoding="utf-8")
        assert workspace_trust.is_trusted(root) is False

        _fail_write_of(monkeypatch, "TECHNICAL_DEBT.md")
        with pytest.raises(generator.InitError):
            _generate()

        assert workspace_trust.is_trusted(root) is False

    def test_a_partial_write_is_not_rolled_back(self, project, monkeypatch,
                                                fake_agent):
        """U7, recorded as a test because the alternative is tempting.
        Rolling back would delete documents out of someone's project on an
        error path, and it would be a lie about the one file that matters:
        AGENTS.md's previous content was overwritten at the first step and
        cannot be restored."""
        _fail_write_of(monkeypatch, "TECHNICAL_DEBT.md")
        with pytest.raises(generator.InitError):
            _generate()
        assert (project / "ARCHITECTURE.md").exists()
        assert not (project / "TECHNICAL_DEBT.md").exists()


# ---------------------------------------------------------------------------
# ---- Project kind ----------------------------------------------------------
# ---------------------------------------------------------------------------

class TestChoosingTheKind:

    def test_an_established_project_gets_a_proposal_and_a_reason(
            self, project, fake_agent):
        seen = []
        _generate(choose_kind=lambda proposal, reason, blank: (
            seen.append((proposal, reason, blank)), proposal)[1])
        proposal, reason, blank = seen[0]
        assert proposal == doc_sets.SOFTWARE
        assert reason
        assert blank is False

    def test_a_blank_folder_is_asked_with_no_proposal(self, tmp_path,
                                                      fake_agent):
        """I13. There is nothing to infer from, so a proposal would be a
        guess wearing a finding's clothes."""
        root = tmp_path / "blank"
        root.mkdir()
        config_loader.initialize(str(root))
        seen = []
        _generate(choose_kind=lambda proposal, reason, blank: (
            seen.append((proposal, blank)), doc_sets.RESEARCH)[1])
        assert seen[0] == (None, True)
        assert (root / "FINDINGS.md").exists()

    def test_cancelling_the_kind_question_writes_nothing(self, project,
                                                         fake_agent):
        notice = _generate(choose_kind=lambda *_a: None)
        assert "Cancelled" in notice["text"]
        assert not (project / "AGENTS.md").exists()

    def test_no_way_to_ask_and_no_flag_refuses(self, project, fake_agent):
        with pytest.raises(generator.InitError):
            _generate(choose_kind=None)

    def test_an_explicit_kind_skips_the_question(self, project, fake_agent):
        asked = []
        _generate(kind=doc_sets.SOFTWARE,
                  choose_kind=lambda *_a: asked.append(1))
        assert asked == []

    def test_an_unknown_explicit_kind_is_refused(self, project, fake_agent):
        with pytest.raises(generator.InitError):
            _generate(kind="webapp")


# ---------------------------------------------------------------------------
# ---- Workspace trust -------------------------------------------------------
# ---------------------------------------------------------------------------

class TestWorkspaceTrust:

    def test_a_trusted_project_stays_trusted(self, project, fake_agent):
        venastine = project / ".venastine"
        venastine.mkdir()
        (project / "AGENTS.md").write_text("old\n", encoding="utf-8")
        workspace_trust.grant_trust(str(project))
        assert workspace_trust.is_trusted(str(project))

        notice = _generate()

        assert workspace_trust.is_trusted(str(project))
        assert "re-granted" in notice["text"]

    def test_an_untrusted_project_is_not_laundered(self, project, fake_agent):
        """I6. `.venastine/` may already hold agents, skills and an mcp.json
        that arrived with a repo someone cloned. Granting trust as a side
        effect of /init would wave all of it through."""
        venastine = project / ".venastine"
        venastine.mkdir()
        (venastine / "mcp.json").write_text('{"mcpServers": {}}',
                                            encoding="utf-8")
        config_loader.initialize(str(project))
        assert not workspace_trust.is_trusted(str(project))

        notice = _generate()

        assert not workspace_trust.is_trusted(str(project))
        assert "not trusted" in notice["text"]

    def test_the_hub_still_counts_towards_the_hash(self, project,
                                                   fake_agent):
        """The other half of I6: no special-casing. If AGENTS.md were
        excluded from the hash, /init would need no re-grant at all — and
        D17 would have a hole shaped exactly like this command."""
        venastine = project / ".venastine"
        venastine.mkdir()
        (project / "AGENTS.md").write_text("old\n", encoding="utf-8")
        before = workspace_trust._content_hash(str(project))

        _generate()

        assert workspace_trust._content_hash(str(project)) != before


class TestTheTrustSettleIsTotal:
    """S17-02. #95 put the trust settle on BOTH paths; the settle itself
    could raise, and sat outside every handler on both of them.

    `grant_trust` raises from either half -- `_content_hash` re-reads every
    file the grant covers, `_save_trust_store` writes the store -- so a
    full disk, a read-only HOME or a file an editor holds took a raw
    `OSError` out of `generate()`. Driven before the fix, through the real
    function with the failure injected at the `open` boundary: both config
    files on disk, `is_trusted` True -> False, the notice GONE, and on the
    CLI (`except InitError` only) a traceback. On the failure path it was
    worse -- the `OSError` replaced the report, discarding exactly the
    "wrote N files before that" accounting #95 existed to add.

    THE REPORT'S OWN RECIPE NO LONGER REPRODUCES, which is worth recording
    beside the fix: it planted a directory at `<store>.tmp`, and batch 144
    gave `_replace_through_temp` a unique `<path>.<hex>.tmp` name, so that
    poison is now ignored. The defect was identical; only the arrangement
    had expired.

    The pre-write capture is the same shape from the other end, and the
    precedent for degrading rather than dying is three functions up in the
    module under repair: `_read_existing_context` catches `OSError` on the
    SAME file for the SAME reason.
    """

    TRUST_STORE = "trusted_projects.json"

    def _trusted(self, project):
        """A project with content to trust, trusted. Both halves matter:
        `is_trusted()` short-circuits True for a project with nothing in
        it, so without the agent file there is no question to ask."""
        agents = project / ".venastine" / "agents"
        agents.mkdir(parents=True)
        (agents / "arrived_with_the_repo.md").write_text(
            "---\nname: x\n---\nbody\n", encoding="utf-8")
        root = os.path.realpath(str(project))
        workspace_trust.grant_trust(root)
        assert workspace_trust.is_trusted(root) is True, (
            "the arrangement is the test: an untrusted project never "
            "reaches the re-grant at all")
        return root

    def _config_run(self, project, **overrides):
        """`--config` alone: no kind question, no model call, and the
        trust settle still happens -- which is why this is the cheap way
        to drive it."""
        kwargs = {
            "project_path": str(project),
            "confirm": lambda _summary: True,
            "notify": lambda _text: None,
            "scaffold_docs": False,
            "scaffold_config": True,
        }
        kwargs.update(overrides)
        return generator.generate(**kwargs)

    # ---- the success path ------------------------------------------------

    def test_a_store_that_cannot_be_written_still_reports_the_files(
            self, project, monkeypatch):
        """The headline. The files are written and the user is told so --
        where before, the whole notice was replaced by a traceback."""
        from project_init import config_files

        self._trusted(project)
        _fail_write_of(monkeypatch, self.TRUST_STORE)

        notice = self._config_run(project)

        venastine = project / ".venastine"
        assert (venastine / config_files.SETTINGS_FILENAME).is_file()
        assert (venastine / config_files.MCP_FILENAME).is_file()
        assert "settings.json" in notice["text"]
        assert "mcp.json" in notice["text"]

    def test_it_says_the_re_grant_did_not_happen(self, project,
                                                 monkeypatch):
        """And says what it costs, in the only terms the user can act on:
        the next launch asks again. `json_store` argues that a trust grant
        which silently did not persist is worse than a crash, and that
        argument is about SILENCE -- this is the end of the silence, not a
        softening of the policy."""
        self._trusted(project)
        _fail_write_of(monkeypatch, self.TRUST_STORE)

        text = self._config_run(project)["text"]

        assert "could NOT be re-granted" in text
        assert "ask about this project" in text

    def test_the_warning_leads_the_report(self, project, monkeypatch):
        """A46. The files are on disk and the user can see them; what they
        cannot see is the trust state, so the half that did not happen
        goes first."""
        self._trusted(project)
        _fail_write_of(monkeypatch, self.TRUST_STORE)

        first = self._config_run(project)["text"].splitlines()[0]

        assert "could NOT be re-granted" in first, (
            f"the warning must lead; the first line was {first!r}")

    def test_a_settled_run_keeps_the_note_last(self, project):
        """The control for the line above, and the half that pins the
        ordering in both directions: a run whose trust settled as intended
        keeps the note where it has always been, as the footnote it is. A
        fix that moved every trust line to the top would pass the test
        above and change the receipt of every successful /init."""
        self._trusted(project)

        lines = self._config_run(project)["text"].splitlines()

        assert "re-granted for the updated" in lines[-1], (
            f"the note belongs last on a settled run; got {lines!r}")
        assert "Wrote" in lines[0]

    def test_no_OSError_leaves_generate(self, project, monkeypatch):
        """Said separately from the assertions above because the TYPE is
        the defect: `main.run_init_command` catches `InitError` only, so
        an `OSError` is the one shape that reaches the user as a
        traceback. A later refactor that raised `InitError` from the
        settle would keep every test above green and still be wrong about
        the success path -- so this one names the class, and the test
        below names the exit code."""
        self._trusted(project)
        _fail_write_of(monkeypatch, self.TRUST_STORE)

        try:
            self._config_run(project)
        except OSError as e:          # pragma: no cover -- the regression
            pytest.fail(f"an OSError escaped generate(): {e!r}")
        except generator.InitError as e:   # pragma: no cover
            pytest.fail(f"the success path raised instead of reporting: {e}")

    # ---- the failure path -----------------------------------------------

    def test_a_failed_re_grant_does_not_discard_the_failure_report(
            self, project, monkeypatch):
        """Both failures at once, which is the realistic arrangement: a
        disk that cannot take the config file cannot take the trust store
        either. The settle ran AFTER `failure` was captured and before it
        was reported, so its exception threw the report away -- including
        the file list that is the only way to tell "nothing happened" from
        "most of it did"."""
        from project_init import config_files

        self._trusted(project)
        _fail_write_of(monkeypatch, config_files.MCP_FILENAME)
        _fail_write_of(monkeypatch, self.TRUST_STORE)

        with pytest.raises(generator.InitError) as exc:
            self._config_run(project)

        message = str(exc.value)
        assert "mcp.json" in message
        assert "Wrote 1 file before that" in message
        assert ".venastine/settings.json" in message
        assert "could NOT be re-granted" in message

    def test_a_write_failure_alone_still_reports_a_good_settle(
            self, project, monkeypatch):
        """The control: the trust note on the failure path must still be
        the real one when the store wrote fine. #95's own test asserts
        this; it is repeated here because the two poisons above are one
        edit away from making it vacuous."""
        from project_init import config_files

        root = self._trusted(project)
        _fail_write_of(monkeypatch, config_files.MCP_FILENAME)

        with pytest.raises(generator.InitError) as exc:
            self._config_run(project)

        assert "re-granted for the updated" in str(exc.value)
        assert workspace_trust.is_trusted(root) is True

    # ---- the pre-write capture ------------------------------------------

    def test_an_unreadable_trust_state_does_not_stop_the_run(
            self, project, monkeypatch):
        """The other end of the same sentence (A47). The capture reads
        every file the grant covers, that read sat before the `try`, and
        one unreadable file killed `/init` before it wrote anything -- as
        a raw `PermissionError`, which on the CLI is a traceback.

        `_read_existing_context`, three functions up in the same module,
        catches `OSError` on the SAME file for the SAME reason and says
        "Degrade like config_loader does". One function answering one
        error two ways is what this closes."""
        from project_init import config_files

        self._trusted(project)
        _fail_read_of(monkeypatch, "arrived_with_the_repo.md")

        notice = self._config_run(project)

        venastine = project / ".venastine"
        assert (venastine / config_files.SETTINGS_FILENAME).is_file()
        assert "could not be read" in notice["text"]
        assert notice["text"].splitlines()[0].startswith(
            "This project's trust state"), (
            "the warning leads here too: this run did something the user "
            "did not ask for -- it proceeded as untrusted")

    def test_an_unreadable_trust_state_attempts_no_re_grant(
            self, project, monkeypatch):
        """I6's hole, from the new direction. An unanswerable trust
        question reads as UNTRUSTED -- `core/workspace_trust.py`'s own
        posture, where `_load_trust_store` returns `{}` for anything
        unreadable and says it fails CLOSED in both senses. Reading it as
        trusted would launder a cloned `.venastine/` in through a door
        opened by one unreadable file, which is a worse answer than
        asking again on the next launch."""
        self._trusted(project)
        granted = []
        monkeypatch.setattr(workspace_trust, "grant_trust",
                            lambda path: granted.append(path))
        _fail_read_of(monkeypatch, "arrived_with_the_repo.md")

        self._config_run(project)

        assert granted == [], (
            "trust was re-granted for a project whose trust state could "
            "not be read")

    def test_an_unanswerable_trust_question_reads_as_untrusted(
            self, project, monkeypatch):
        """A47's `False`, asserted where it is decided rather than only
        through its consequence.

        THE CONTROL FOUND THIS ONE. The end-to-end test above passed with
        `_trust_before` returning True, because `_settle_trust` checks
        `problem` before it looks at `was_trusted` and returns early --
        so the belt and the braces hold the same trousers and neither was
        pinned on its own. Both are worth having and both are pinned now:
        this test is the capture's answer, and the one above is what
        happens if the settle ever reads `was_trusted` first.
        """
        self._trusted(project)
        _fail_read_of(monkeypatch, "arrived_with_the_repo.md")

        was_trusted, problem = generator._trust_before(
            os.path.realpath(str(project)))

        assert was_trusted is False, (
            "an unanswerable trust question must read as UNTRUSTED -- "
            "reading it as trusted launders a cloned .venastine/ in "
            "through a door opened by one locked file")
        assert "could not be read" in problem, (
            "and the reason has to reach the user, or the next launch's "
            "trust prompt is the only evidence they get")

    # ---- through the shell ----------------------------------------------

    def test_the_cli_reports_a_failed_re_grant_and_exits_zero(
            self, project, monkeypatch, capsys):
        """A46 through the shell that had the traceback. The exit code is
        the half a script sees, and the ruling is that files on disk are a
        finished `/init`: the trust bookkeeping is reported, not promoted
        to a failure. Driven through `run_init_command` rather than
        asserted of it, because the handler set is the defect -- `except
        InitError` is still all it catches."""
        import main
        from tests.conftest import FakeStdinReader

        self._trusted(project)
        _fail_write_of(monkeypatch, self.TRUST_STORE)

        reader = FakeStdinReader(["y"])
        monkeypatch.setattr(main, "_stdin_reader", lambda: reader)
        monkeypatch.setattr(main.sys.stdin, "isatty", lambda: True)
        args = main.build_parser().parse_args(["--init", "--project-config"])

        code = main.run_init_command(args, "ANTHROPIC", "m")

        out = capsys.readouterr().out
        assert code == 0, (
            "the CLI reported a failure for a run that wrote every "
            "file it was asked to")
        assert "could NOT be re-granted" in out
        assert "settings.json" in out


# ---------------------------------------------------------------------------
# ---- The TUI half ----------------------------------------------------------
# ---------------------------------------------------------------------------
#
# Driven through Textual's pilot rather than by calling the handler, for
# test_tui.py's reason: a handler called by hand proves the function works,
# not that the app wires it up. Both modals are asserted through the WORKER'S
# OUTCOME rather than through the modal rendering -- a modal that appears and
# drops its answer leaves the worker blocked on a queue forever, which
# presents as a hang and not as a failure.

@pytest.mark.asyncio
async def test_the_tui_asks_the_kind_then_confirms_then_writes(
        project, fake_agent, monkeypatch):
    from project_init.tui_commands import _cmd_init
    from tui.app import VenastineApp
    from tui.screens import ConfirmScreen, ProjectKindScreen

    app = VenastineApp("ANTHROPIC", "test-model", {})
    async with app.run_test() as pilot:
        _cmd_init(app, "")

        assert await settle(
            pilot, lambda: isinstance(app.screen, ProjectKindScreen)), \
            "the project-kind modal never opened"
        app.screen.dismiss("software")

        assert await settle(
            pilot, lambda: isinstance(app.screen, ConfirmScreen)), \
            "the confirmation never opened"
        app.screen.dismiss(True)

        assert await settle(
            pilot,
            lambda: (project / "AGENTS.md").exists()), \
            "the worker never wrote AGENTS.md"
        assert await settle(pilot, lambda: app._busy is False)


@pytest.mark.asyncio
async def test_dismissing_the_tui_confirmation_writes_nothing(
        project, fake_agent):
    """Escape on the confirmation must decline, not hang. The worker is
    parked on a queue; a dismissal carrying no value never unblocks it."""
    from project_init.tui_commands import _cmd_init
    from tui.app import VenastineApp
    from tui.screens import ConfirmScreen, ProjectKindScreen

    app = VenastineApp("ANTHROPIC", "test-model", {})
    async with app.run_test() as pilot:
        _cmd_init(app, "--software")

        assert await settle(
            pilot, lambda: isinstance(app.screen, ConfirmScreen))
        await pilot.press("escape")

        assert await settle(pilot, lambda: app._busy is False), \
            "the worker never came back — the dismissal carried no value"
        assert not (project / "AGENTS.md").exists()
        assert not (project / "ARCHITECTURE.md").exists()
        assert not isinstance(app.screen, ProjectKindScreen)


@pytest.mark.asyncio
async def test_cancelling_the_kind_modal_never_reaches_the_confirmation(
        project, fake_agent):
    from project_init.tui_commands import _cmd_init
    from tui.app import VenastineApp
    from tui.screens import ConfirmScreen, ProjectKindScreen

    app = VenastineApp("ANTHROPIC", "test-model", {})
    async with app.run_test() as pilot:
        _cmd_init(app, "")

        assert await settle(
            pilot, lambda: isinstance(app.screen, ProjectKindScreen))
        await pilot.press("escape")

        assert await settle(pilot, lambda: app._busy is False)
        assert not isinstance(app.screen, ConfirmScreen)
        assert not (project / "AGENTS.md").exists()


@pytest.mark.asyncio
async def test_the_kind_modal_is_told_what_was_proposed(project, fake_agent):
    """§23 moved these arguments into a Request payload dict, so a typo in
    a key now silently shows an empty modal instead of failing at a
    signature. The pilot above only dismisses the screen; this asserts the
    screen was given something to render."""
    from project_init.tui_commands import _cmd_init
    from tui.app import VenastineApp
    from tui.screens import ProjectKindScreen

    app = VenastineApp("ANTHROPIC", "test-model", {})
    async with app.run_test() as pilot:
        _cmd_init(app, "")
        assert await settle(
            pilot, lambda: isinstance(app.screen, ProjectKindScreen))
        # Captured and DISMISSED before asserting. A failed assertion with
        # the modal still up leaves the worker parked on its queue and
        # blocks run_test()'s teardown, so the regression presents as a
        # stalled suite rather than a red test (BREAKING_CHANGES §14).
        # Releasing first costs nothing and makes this one fail properly.
        proposal, reason, blank = (app.screen._proposal, app.screen._reason,
                                   app.screen._blank)
        app.screen.dismiss(None)
        assert await settle(pilot, lambda: app._busy is False)

        assert proposal == doc_sets.SOFTWARE
        assert "Python" in reason
        assert blank is False


@pytest.mark.asyncio
async def test_the_confirmation_is_told_what_it_is_confirming(project,
                                                              fake_agent):
    """The other half: the diff summary travels in the payload too."""
    from project_init.tui_commands import _cmd_init
    from tui.app import VenastineApp
    from tui.screens import ConfirmScreen

    app = VenastineApp("ANTHROPIC", "test-model", {})
    async with app.run_test() as pilot:
        _cmd_init(app, "--software")
        assert await settle(
            pilot, lambda: isinstance(app.screen, ConfirmScreen))
        body, label = app.screen._body, app.screen._confirm_label
        app.screen.dismiss(False)
        assert await settle(pilot, lambda: app._busy is False)

        assert "AGENTS.md" in body
        assert label == "Write"


@pytest.mark.asyncio
async def test_an_explicit_flag_skips_the_kind_modal(project, fake_agent):
    from project_init.tui_commands import _cmd_init
    from tui.app import VenastineApp
    from tui.screens import ConfirmScreen

    app = VenastineApp("ANTHROPIC", "test-model", {})
    async with app.run_test() as pilot:
        _cmd_init(app, "--research")
        assert await settle(
            pilot, lambda: isinstance(app.screen, ConfirmScreen)), \
            "--research should go straight to the confirmation"
        app.screen.dismiss(True)
        assert await settle(pilot, lambda: (project / "FINDINGS.md").exists())


# ---------------------------------------------------------------------------
# ---- Scaffolding the configuration (§24 I17) ------------------------------
# ---------------------------------------------------------------------------

class TestScaffoldingTheConfiguration:
    """`--config`: the two files, the two directories, and one consent.

    The properties worth pinning are the ones the assembly can silently
    lose -- that it costs nothing, that it never lands on a file somebody
    tuned, that the trust settle still happens when there are no documents
    to trigger it, and that the shadow report reaches the user BEFORE the
    question rather than in the receipt afterwards.
    """

    def _run(self, project, said, **overrides):
        kwargs = {
            "project_path": str(project),
            "confirm": lambda summary: said.append("CONSENT " + summary) or True,
            "notify": said.append,
            "scaffold_docs": False,
            "scaffold_config": True,
        }
        kwargs.update(overrides)
        return generator.generate(**kwargs)

    def _venastine(self, project):
        return project / ".venastine"

    def test_it_writes_both_files_and_both_directories(self, project):
        from project_init import config_files

        said = []
        notice = self._run(project, said)
        root = self._venastine(project)
        assert (root / config_files.SETTINGS_FILENAME).is_file()
        assert (root / config_files.MCP_FILENAME).is_file()
        for name in config_files.TIER_DIRS:
            assert (root / name).is_dir(), (
                f"{name}/ is where a project-tier agent or skill goes, and "
                f"the directory name is the only place that is written down "
                f"outside the README")
        assert "settings.json" in notice["text"]

    def test_the_files_end_with_a_newline(self, project):
        """These two are the first files written through json_store that a
        human is meant to edit and COMMIT, and a committed file with no
        final newline carries git's marker in every diff of it."""
        from project_init import config_files

        self._run(project, [])
        for name in (config_files.SETTINGS_FILENAME,
                     config_files.MCP_FILENAME):
            text = (self._venastine(project) / name).read_text(
                encoding="utf-8")
            assert text.endswith("\n"), f"{name} has no trailing newline"

    def test_it_costs_nothing(self, project, monkeypatch):
        """The whole reason `--config` is a flag and not an addition to a
        normal run: no initializer, no kind question, no spend.

        The model call is not merely unfaked here -- it is made to RAISE,
        so a future refactor that reaches it fails loudly instead of
        quietly billing everyone who runs the command.
        """
        from core.loop import RunAgentLoop

        def _explode(**_kwargs):
            raise AssertionError("--config made a model call")

        monkeypatch.setattr(RunAgentLoop, "run_agent_conversation",
                            staticmethod(_explode))
        asked = []
        self._run(project, [],
                  choose_kind=lambda *a: asked.append(a) or "software")
        assert asked == [], "--config asked which kind of project this is"

    def test_one_consent_covers_the_files_and_the_directories(self, project):
        said = []
        self._run(project, said)
        consent = [line for line in said if line.startswith("CONSENT ")]
        assert len(consent) == 1, (
            "one command, one question -- eight prompts is the shape of "
            "consent that gets clicked through, which is why I5 exists")
        assert ".venastine/settings.json" in consent[0]
        assert ".venastine/mcp.json" in consent[0]
        assert ".venastine/agents/" in consent[0]

    def test_declining_writes_nothing(self, project):
        notice = self._run(project, [], confirm=lambda _summary: False)
        assert not self._venastine(project).exists(), (
            "a declined --config left a .venastine/ behind, which is also "
            "a project that now has to answer a trust prompt")
        assert "Declined" in notice["text"]

    def test_a_pipe_writes_nothing_and_says_why(self, project):
        """V6's sixth instance again: the inability to ask is not
        permission to proceed."""
        notice = self._run(project, [], confirm=None)
        assert not self._venastine(project).exists()
        assert "confirm" in notice["text"]

    def test_an_existing_file_is_left_exactly_as_it_was(self, project):
        """I12, applied to the file it was written for. A scaffold of
        defaults landing on a settings.json somebody tuned would be this
        command destroying the thing it exists to help you start.

        Per FILE, so a project with a settings.json and no mcp.json still
        gets the mcp.json.
        """
        from project_init import config_files

        root = self._venastine(project)
        root.mkdir()
        mine = '{"tui": {"theme": "nord"}}'
        (root / config_files.SETTINGS_FILENAME).write_text(
            mine, encoding="utf-8")

        said = []
        notice = self._run(project, said)
        assert (root / config_files.SETTINGS_FILENAME).read_text(
            encoding="utf-8") == mine
        assert (root / config_files.MCP_FILENAME).is_file()
        assert "Left alone" in notice["text"]
        assert any("Leaving existing configuration" in line for line in said)

    def test_only_directories_created_omits_the_wrote_line(self, project):
        """#419: both files committed, tier directories untracked by git.
        The receipt must start at `Created:`, not at `Wrote 0 files: `."""
        from project_init import config_files

        root = self._venastine(project)
        root.mkdir()
        for name in (config_files.SETTINGS_FILENAME,
                     config_files.MCP_FILENAME):
            (root / name).write_text("{}", encoding="utf-8")

        notice = self._run(project, [])
        assert "Wrote" not in notice["text"]
        assert notice["text"].startswith("Created: ")
        assert "Left alone" in notice["text"]

    def test_a_second_run_reports_only_what_it_looked_at(self, project):
        """#95's complaint, in the happy direction: a `--config` run that
        found everything in place must not report on a document set it
        never opened."""
        self._run(project, [])
        notice = self._run(project, [])
        assert "Nothing to do" in notice["text"]
        assert "AGENTS.md" not in notice["text"]

    def test_the_trust_grant_survives_the_write(self, project):
        """I6, reached by the path that has no documents in it.

        A project with no `.venastine/` is vacuously trusted -- there is
        nothing to trust -- so creating one flips `is_trusted()` from a
        shortcut to a hash comparison. The user authored this content a
        moment ago, so the re-grant is unambiguous; without it, running
        the command would cost them a trust prompt for their own file.
        """
        assert workspace_trust.is_trusted(str(project)), \
            "the fixture is already untrusted, so this proves nothing"
        notice = self._run(project, [])
        assert workspace_trust.is_trusted(str(project)), notice["text"]
        assert "trust" in notice["text"].lower()

    def test_an_untrusted_project_is_not_laundered_into_a_trusted_one(
            self, project):
        """The other half of I6, and the reason it is only half. An
        untrusted `.venastine/` may already hold agents, skills and an
        mcp.json that arrived with a repo somebody cloned; granting trust
        as a side effect of writing one file into it would wave all of
        that through -- a hole in D17 opened from a direction the trust
        prompt never sees.
        """
        root = self._venastine(project)
        (root / "agents").mkdir(parents=True)
        (root / "agents" / "theirs.md").write_text(
            "---\nname: theirs\ndescription: d\n---\n\nBody.\n",
            encoding="utf-8")
        assert not workspace_trust.is_trusted(str(project))

        notice = self._run(project, [])
        assert not workspace_trust.is_trusted(str(project))
        assert "not trusted" in notice["text"]

    def test_the_shadow_report_arrives_before_the_question(self, project):
        """§24 I16. A project settings.json beats the user's by PRESENCE,
        so this file starts deciding keys the user's own file was
        deciding -- said where it can still change the answer, not in the
        receipt afterwards.
        """
        import json
        import pathlib

        # `_isolated_home` has already pointed HOME at tmp_path, and
        # _user_config_dir() resolves from it at call time.
        user_dir = pathlib.Path(config_loader._user_config_dir())
        user_dir.mkdir(parents=True, exist_ok=True)
        (user_dir / "settings.json").write_text(
            json.dumps({"compaction": {"strength": 5}}), encoding="utf-8")

        said = []
        self._run(project, said)
        shadow = [i for i, line in enumerate(said)
                  if "compaction.strength" in line]
        consent = [i for i, line in enumerate(said)
                   if line.startswith("CONSENT ")]
        assert shadow, "the report never mentioned the key it takes over"
        assert shadow[0] < consent[0], (
            "the shadow report came after the consent, where it can no "
            "longer change the answer")

    def test_a_kind_beside_it_writes_both_halves(self, project, fake_agent):
        """One command, one consent, documents and configuration."""
        from project_init import config_files

        said = []
        notice = self._run(project, said, scaffold_docs=True, kind="software")
        assert len([line for line in said
                    if line.startswith("CONSENT ")]) == 1
        assert (project / "AGENTS.md").is_file()
        assert (self._venastine(project)
                / config_files.SETTINGS_FILENAME).is_file()
        assert "AGENTS.md" in notice["text"]
        assert ".venastine/settings.json" in notice["text"]


class TestTheInitFlags:
    """`/init`'s own parsing, which grew a third flag and a loop."""

    def _errors(self, args):
        class _T:
            def __init__(self):
                self.errors = []

            def write_error(self, text):
                self.errors.append(text)

        class _App:
            _busy = True   # stop before the worker; parsing is the subject

            def __init__(self):
                self._transcript = _T()

        from project_init.tui_commands import _cmd_init
        app = _App()
        _cmd_init(app, args)
        return app._transcript.errors

    @pytest.mark.parametrize("args,expected", [
        ("", (None, False)),
        ("--config", (None, True)),
        ("--software", ("software", False)),
        ("--software --config", ("software", True)),
        # Either written order. Handling one flag and then the other in a
        # fixed sequence is exactly how that stopped being true for
        # /research's --grant and --attended.
        ("--config --research", ("research", True)),
        ("--CONFIG", (None, True)),
    ])
    def test_the_flags_compose_in_either_order(self, args, expected):
        from project_init.tui_commands import _split_init_flags

        kind, config, problem = _split_init_flags(args)
        assert problem is None
        assert (kind, config) == expected

    @pytest.mark.parametrize("args", [
        "--webapp",
        # Accepted before this batch, via a single `.lstrip("-")`.
        "software",
        "---software",
        "--software --research",
    ])
    def test_what_is_refused(self, args):
        from project_init.tui_commands import _split_init_flags

        _kind, _config, problem = _split_init_flags(args)
        assert problem, f"{args!r} was accepted"
        assert "Usage: /init" in problem
        assert self._errors(args), "the refusal never reached the transcript"

    def test_config_alone_means_config_only(self, project, monkeypatch):
        """The rule in one place: `--config` by itself skips the document
        set, and named beside a kind it does both."""
        from project_init.tui_commands import _split_init_flags

        for args, docs in (("--config", False), ("--software --config", True),
                           ("--software", True), ("", True)):
            kind, config, _problem = _split_init_flags(args)
            assert (not config or kind is not None) is docs, args


@pytest.mark.asyncio
async def test_config_only_goes_straight_to_one_confirmation(project,
                                                             monkeypatch):
    """`/init --config` end to end: worker, modal, files.

    The unit tests above drive generate() directly, so none of them can
    see the shell half -- that the kind modal never opens, that the one
    consent is a ConfirmScreen and not a Choice, and that `_busy` is
    released on a path with no model call in it to release it.

    The initializer is made to RAISE rather than merely left unfaked: a
    config-only run that reached it would otherwise pass here by
    answering with a fixture.
    """
    from core.loop import RunAgentLoop
    from project_init import config_files
    from project_init.tui_commands import _cmd_init
    from tui.app import VenastineApp
    from tui.screens import ConfirmScreen

    def _explode(**_kwargs):
        raise AssertionError("/init --config made a model call")

    monkeypatch.setattr(RunAgentLoop, "run_agent_conversation",
                        staticmethod(_explode))

    app = VenastineApp("ANTHROPIC", "test-model", {})
    async with app.run_test() as pilot:
        _cmd_init(app, "--config")
        assert await settle(
            pilot, lambda: isinstance(app.screen, ConfirmScreen)), \
            "--config never reached its one consent"
        body = app.screen._body
        app.screen.dismiss(True)
        assert await settle(pilot, lambda: app._busy is False)

    assert ".venastine/settings.json" in body
    root = project / ".venastine"
    assert (root / config_files.SETTINGS_FILENAME).is_file()
    assert (root / config_files.MCP_FILENAME).is_file()


def test_an_unknown_flag_is_reported(project):
    """Registered and reachable, and a typo says so rather than becoming a
    chat turn — the registry's rule for unknown commands, applied to args."""
    from tui.commands import registry as commands

    assert commands.get("init") is not None

    class _T:
        def __init__(self):
            self.errors = []

        def write_error(self, text):
            self.errors.append(text)

    class _App:
        _busy = False

        def __init__(self):
            self._transcript = _T()

    from project_init.tui_commands import _cmd_init
    app = _App()
    _cmd_init(app, "--webapp")
    assert app._transcript.errors and "webapp" in app._transcript.errors[0]


@pytest.mark.asyncio
async def test_an_unrecognised_kind_answer_cancels(project, fake_agent):
    """The fail-safe decode, exercised by the value that actually reaches
    it. Escape dismisses with None, which cancels whether or not the guard
    is there — so that path proves nothing. `_release_permission_channel`
    puts a bare FALSE on app shutdown, and without the guard that False is
    returned as if it were a project kind.

    Same rule ask_review_blocking follows, and the reason it is a rule: a
    dismissal path added later must cancel rather than scaffold a document
    set nobody chose.
    """
    from project_init.tui_commands import _cmd_init
    from tui.app import VenastineApp
    from tui.screens import ConfirmScreen, ProjectKindScreen

    app = VenastineApp("ANTHROPIC", "test-model", {})
    async with app.run_test() as pilot:
        _cmd_init(app, "")

        assert await settle(
            pilot, lambda: isinstance(app.screen, ProjectKindScreen))
        app.screen.dismiss(False)  # what the shutdown release puts

        assert await settle(pilot, lambda: app._busy is False)
        assert not isinstance(app.screen, ConfirmScreen)
        assert not (project / "AGENTS.md").exists()

        # Nothing is written either way: generate() refuses an unrecognised
        # kind downstream, so asserting on files passes with or without the
        # guard. What the guard buys is WHICH outcome -- a clean
        # cancellation, rather than an error quoting an internal value the
        # user neither chose nor typed.
        entries = app._transcript._entries
        assert any(role == "system" and "Cancelled" in text
                   for role, text in entries), entries
        assert not any(role == "error" for role, _text in entries), entries


class TestTheCliInitGoesDownTheChannel:
    """§29 (N5), audit #7. §23 slice 1 said generate()'s confirm and
    choose_kind are "a shell-agnostic API the CLI implements too" and
    moved the TUI onto the response channel. The CLI is the half that was
    never moved, and kept two guards written by hand.
    """

    @staticmethod
    def _run(monkeypatch, tmp_path, lines, interactive=True, argv=()):
        """Drive run_init_command, capturing what generate() was handed.

        `args` comes off the REAL parser rather than a SimpleNamespace.
        The hand-made one was a second copy of the flag set and went stale
        the first time a flag was added, failing four tests with an
        AttributeError that said nothing about what any of them was for --
        and an argv is what run_init_command is actually handed.
        """
        import main
        from project_init import generator
        from tests.conftest import FakeStdinReader

        seen = {}

        def _fake_generate(**kwargs):
            seen.update(kwargs)
            return {"text": "did nothing", "written": []}

        reader = FakeStdinReader(lines)
        monkeypatch.setattr(main, "_stdin_reader", lambda: reader)
        monkeypatch.setattr(generator, "generate", _fake_generate)
        monkeypatch.setattr(main.sys.stdin, "isatty", lambda: interactive)

        args = main.build_parser().parse_args(["--init", *argv])
        code = main.run_init_command(args, "ANTHROPIC", "m")
        return code, seen, reader

    def test_the_config_flag_alone_asks_for_no_documents(self, monkeypatch,
                                                         tmp_path):
        """§24 I17 through the CLI: `--init --project-config` is the
        configuration and nothing else, so the generator is told not to
        touch the document set -- which is what keeps it from making a
        model call, asking the kind question, or costing anything."""
        code, seen, _reader = self._run(monkeypatch, tmp_path, [],
                                        argv=["--project-config"])
        assert code == 0
        assert seen["scaffold_config"] is True
        assert seen["scaffold_docs"] is False

    def test_a_kind_beside_it_asks_for_both(self, monkeypatch, tmp_path):
        """Named with a kind it is both halves, under one consent."""
        code, seen, _reader = self._run(
            monkeypatch, tmp_path, [],
            argv=["--project-config", "--software-project"])
        assert code == 0
        assert (seen["scaffold_config"], seen["scaffold_docs"]) == (True, True)
        assert seen["kind"] == doc_sets.SOFTWARE

    def test_without_it_nothing_is_scaffolded_into_venastine(self,
                                                             monkeypatch,
                                                             tmp_path):
        """The default is unchanged: a plain --init writes documents and
        does not create a `.venastine/` in a project that has none."""
        code, seen, _reader = self._run(monkeypatch, tmp_path, [])
        assert code == 0
        assert (seen["scaffold_config"], seen["scaffold_docs"]) == (False, True)

    def test_confirm_is_asked_through_the_channel(self, monkeypatch, tmp_path):
        code, seen, reader = self._run(monkeypatch, tmp_path, ["y"])
        assert code == 0
        assert seen["confirm"]("ARCHITECTURE.md, AGENTS.md") is True
        assert reader.prompts, "nothing was ever put to the user"

    def test_choose_kind_is_asked_through_the_channel(self, monkeypatch,
                                                     tmp_path):
        _, seen, _ = self._run(monkeypatch, tmp_path, ["research"])
        assert seen["choose_kind"]("software", "it has a setup.py",
                                   False) == "research"

    def test_the_prompts_carry_no_deadline(self, monkeypatch, tmp_path):
        """N2. There is no run waiting on this answer, so a deadline
        would only discard the answer of someone who stepped away
        mid-decision -- and it must not claim one it does not have."""
        _, seen, reader = self._run(monkeypatch, tmp_path, ["y"])
        seen["confirm"]("some files")
        assert reader.timeouts == [None]
        assert "s)" not in reader.prompts[0], reader.prompts[0]

    def test_a_pipe_passes_no_confirm_route_at_all(self, monkeypatch,
                                                   tmp_path):
        """The trap in the migration. generate() reads confirm=None as
        "report what you WOULD write without writing it" (I5/V6) -- which
        is not the same answer as a channel that declines. Handing it a
        channel on a pipe turns a dry run into a refusal.
        """
        _, seen, _ = self._run(monkeypatch, tmp_path, [], interactive=False)
        assert seen["confirm"] is None
        assert seen["choose_kind"] is None


# ===========================================================================
# ---- §31 (H7), #55: read_project_doc reads a page, not the file -----------
# ===========================================================================


class TestReadingOnePageCostsOnePage:
    """This was `text = f.read()` followed by
    `text[offset:offset + INIT_READ_CHARS]`, so returning 20,000 characters
    of a 30 MB document cost 60 MB of peak traced memory -- and cost it
    AGAIN on every page, because each call re-read the whole file to slice a
    different part of it.

    Not fixed with read_run's getsize guard, deliberately: refusing a large
    document is not what this tool is for. I7 chose INIT_READ_CHARS so that
    /init could page through exactly such a document, and a size check would
    have removed the capability instead of the cost.
    """

    def _long_doc(self, project, chars):
        path = project / "LONG.md"
        path.write_text("z" * chars, encoding="utf-8")
        return path

    def test_the_whole_file_is_not_held_to_return_one_page(self, project):
        import tracemalloc

        self._long_doc(project, 4_000_000)

        tracemalloc.start()
        try:
            result = project_docs.read_run({"path": "LONG.md"})
            _current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        assert len(result["content"]) == config.INIT_READ_CHARS
        assert peak < 1_000_000, (
            f"{peak} bytes held to return {config.INIT_READ_CHARS} "
            "characters -- the whole file is still being read")

    def test_a_LATER_page_does_not_re_read_the_prefix_into_memory(self,
                                                                  project):
        """The half a size check would not have fixed. A paging loop used to
        pay for the entire document on every call, so page 100 cost the same
        as page 1 and both cost the whole file."""
        import tracemalloc

        self._long_doc(project, 4_000_000)

        tracemalloc.start()
        try:
            result = project_docs.read_run({"path": "LONG.md",
                                            "offset": 3_000_000})
            _current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        assert len(result["content"]) == config.INIT_READ_CHARS
        assert peak < 1_000_000, (
            f"{peak} bytes held to return a page from offset 3,000,000")

    def test_paging_still_reaches_the_same_text(self, project):
        """The behaviour, not the cost. A bound that returned the wrong
        characters would pass both tests above."""
        body = "".join(str(i % 10) for i in range(50_000))
        (project / "LONG.md").write_text(body, encoding="utf-8")

        first = project_docs.read_run({"path": "LONG.md"})
        offset = int(first["message"].split("offset=")[1].split()[0].strip("."))
        second = project_docs.read_run({"path": "LONG.md", "offset": offset})

        assert first["content"] == body[:config.INIT_READ_CHARS]
        assert second["content"] == body[offset:offset + config.INIT_READ_CHARS]
        assert first["content"] + second["content"] == body[:offset +
                                                            len(second["content"])]

    def test_truncated_is_true_while_there_is_more_and_false_at_the_end(
            self, project):
        """`truncated` used to be computed from len(text), which is the read
        that was removed. It is answered now by looking one character past
        the page -- so the two ends of the document have to be checked
        separately, because a bound that always says True would satisfy the
        paging test above."""
        body = "y" * (config.INIT_READ_CHARS + 10)
        (project / "LONG.md").write_text(body, encoding="utf-8")

        first = project_docs.read_run({"path": "LONG.md"})
        last = project_docs.read_run({"path": "LONG.md",
                                      "offset": config.INIT_READ_CHARS})

        assert first["truncated"] is True
        assert last["truncated"] is False
        assert last["content"] == "y" * 10

    def test_a_document_shorter_than_one_page_is_returned_whole(self,
                                                                project):
        (project / "SHORT.md").write_text("# tiny\n", encoding="utf-8")
        result = project_docs.read_run({"path": "SHORT.md"})

        assert result["content"] == "# tiny\n"
        assert result["truncated"] is False
        assert "message" not in result

    def test_an_offset_past_the_end_is_empty_rather_than_an_error(self,
                                                                  project):
        (project / "SHORT.md").write_text("# tiny\n", encoding="utf-8")
        result = project_docs.read_run({"path": "SHORT.md", "offset": 999999})

        assert result["content"] == ""
        assert result["truncated"] is False


class TestAnUnlistableProjectEndsInALine:
    """#255, batch 213. The kind question's two walks ran before the write
    `try`, so an OSError from either left generate() as itself, and the
    CLI, which catches InitError, printed a traceback. The owner took both
    halves: those walks raise InitError, and the CLI catches OSError for
    whatever escapes next."""

    @pytest.mark.parametrize("walk", ["is_blank", "propose_kind"])
    def test_a_walk_that_cannot_list_is_an_init_error(
            self, project, monkeypatch, walk):
        def refuse(_root):
            raise PermissionError(13, "Permission denied", str(project))

        target = manifest if walk == "is_blank" else generator
        monkeypatch.setattr(target, walk, refuse)
        with pytest.raises(generator.InitError,
                           match="Could not read the project directory"):
            _generate(project_path=str(project))

    def _cli(self, monkeypatch, project):
        import main

        monkeypatch.setattr(main.sys.stdin, "isatty", lambda: False)
        args = main.build_parser().parse_args(["--init"])
        return main.run_init_command(args, "ANTHROPIC", "m")

    def test_the_cli_reports_the_walk_and_fails(self, project, monkeypatch,
                                               capsys):
        def refuse(_root):
            raise PermissionError(13, "Permission denied", str(project))

        monkeypatch.setattr(manifest, "is_blank", refuse)
        assert self._cli(monkeypatch, project) == 1
        assert "Could not read the project directory" in capsys.readouterr().out

    def test_the_cli_reports_an_os_error_nothing_converted(
            self, project, monkeypatch, capsys):
        """The half for the next escape: an OSError from anywhere in
        generate() ends the CLI with a line and exit 1, not a stack."""
        def escape(**_kwargs):
            raise NotADirectoryError(20, "Not a directory", str(project))

        monkeypatch.setattr(generator, "generate", escape)
        assert self._cli(monkeypatch, project) == 1
        out = capsys.readouterr().out
        assert "[--init stopped:" in out and "Not a directory" in out
