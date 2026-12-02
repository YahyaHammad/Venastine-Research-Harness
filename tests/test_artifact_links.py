"""
test_artifact_links.py

ROADMAP_v3 §129 (batch 304): what the harness writes and reads under
`output/<run>/` does not go through a link, and report.pdf fetches nothing.

Found by an outside review of PR #312 and verified against the code: every
artifact was written with `open(path, "w")`, which writes THROUGH a link at
the name -- the harness, outside every sandbox, writing into whatever file
the link points at -- and `output/` sits inside the workspace, which the
agent writes once its file or shell tools are on. The same was true of the
run's folders, and on the read side `supplied/` was listed wherever it led.
And report.pdf rendered the model's Markdown, raw HTML included, through
WeasyPrint's default fetcher, which reads `file:` URLs and fetches the rest.

  AW1  every artifact replaces its name rather than writing through it, and
       keeps the bytes `open(path, "w")` wrote
  AW2  a run folder, or its sources/ or code/, that is a link is refused,
       naming it; OUTPUT_DIR itself may be one
  AW3  report.pdf is rendered with a fetcher that fetches nothing, and
       written by replacing its name
  AW4  a supplied/ folder, or a run folder, that is a link is not read
"""

import os
import sys
import types
from uuid import uuid4

import pytest

import config
import json_store
from core.reasoning import output_writer, pipeline_storage, wanted_sources
from core.reasoning.base import Claim, PipelineRun
from core.reasoning.output_writer import write_run_artifacts
from security import protected_paths

PROTECTED = "the bytes of a file the agent must not be able to overwrite\n"


def _run() -> PipelineRun:
    run = PipelineRun(user_query="q")
    run.run_id = uuid4()
    run.plan = {"outline": ["one"]}
    run.raw_response = "A raw response."
    run.claims = [Claim(id="C1", text="Claim one.", type="factual",
                        confidence_tier="HIGH", score_breakdown={"base": 0.9})]
    run.log("Pass 0: plan produced.")
    run.final_report = "# Report\n\nThe answer is 42."
    run.source_documents = [{"url": "https://example.org/a", "title": "A",
                             "tool": "fetch_url", "retrieved_at": "now",
                             "sha256": "ab" * 32, "chars": 4,
                             "text": "page"}]
    return run


@pytest.fixture
def output(tmp_path, monkeypatch):
    root = tmp_path / "output"
    root.mkdir()
    monkeypatch.setattr(config, "OUTPUT_DIR", str(root))
    return root


@pytest.fixture
def protected(tmp_path):
    target = tmp_path / "elsewhere" / "settings.json"
    target.parent.mkdir()
    target.write_text(PROTECTED, encoding="utf-8")
    return target


def _symlink(link, target, folder=False):
    try:
        os.symlink(target, link, target_is_directory=folder)
    except (OSError, NotImplementedError):
        pytest.skip("this machine does not let a test make a symbolic link")


def _link_folder(link, target):
    """A folder link: a symbolic link, or on Windows without the privilege
    for one, a junction -- which `islink` does not report and `realpath`
    follows, so it is the harder case."""
    try:
        os.symlink(target, link, target_is_directory=True)
        return
    except (OSError, NotImplementedError):
        pass
    if sys.platform != "win32":
        pytest.skip("no folder link could be made")
    import _winapi
    _winapi.CreateJunction(str(target), str(link))


# ===========================================================================
# ---- AW1: a link at an artifact's name -------------------------------------
# ===========================================================================

class TestALinkAtTheName:

    def test_settings_export_replaces_a_hard_link(self, output, protected):
        run_id = pipeline_storage.create_pipeline_run("q", settings={"kind": "start"})
        folder = output / str(run_id)
        folder.mkdir()
        settings_file = folder / "run_settings.json"
        os.link(protected, settings_file)

        output_writer.write_settings_artifact(run_id)

        assert protected.read_text(encoding="utf-8") == PROTECTED
        assert os.stat(settings_file).st_ino != os.stat(protected).st_ino

    @pytest.mark.parametrize("name", ["report.md", "trace.md", "00_plan.md",
                                      "claim_graph.html",
                                      "confidence_chart.svg"])
    def test_a_hard_link_is_replaced_and_its_file_kept(self, output,
                                                      protected, name):
        """The measured shape batch 146 fixed for `write`: a hard link IS
        the file, so nothing about the path shows it."""
        run = _run()
        folder = output / str(run.run_id)
        (folder / "sources").mkdir(parents=True)
        (folder / "code").mkdir()
        os.link(protected, folder / name)

        write_run_artifacts(run)

        assert protected.read_text(encoding="utf-8") == PROTECTED
        assert os.stat(folder / name).st_ino != os.stat(protected).st_ino

    @pytest.mark.parametrize("name", ["index.json", "ab" * 32 + ".txt"])
    def test_the_sources_files_too(self, output, protected, name):
        run = _run()
        folder = output / str(run.run_id)
        (folder / "sources").mkdir(parents=True)
        (folder / "code").mkdir()
        os.link(protected, folder / "sources" / name)

        write_run_artifacts(run)

        assert protected.read_text(encoding="utf-8") == PROTECTED

    def test_a_symbolic_link_is_replaced_and_its_target_kept(
            self, output, protected):
        run = _run()
        folder = output / str(run.run_id)
        (folder / "sources").mkdir(parents=True)
        (folder / "code").mkdir()
        _symlink(folder / "report.md", protected)

        write_run_artifacts(run)

        assert protected.read_text(encoding="utf-8") == PROTECTED
        assert not os.path.islink(folder / "report.md")
        assert "The answer is 42." in (folder / "report.md").read_text(
            encoding="utf-8")

    def test_the_bytes_are_what_open_w_wrote(self, output):
        """`newline=None`, so Windows still gets CRLF and nothing a reader
        or a diff of an older run sees changes."""
        run = _run()
        run.log("Pass 1: drafted.")
        folder = write_run_artifacts(run)
        with open(os.path.join(folder, "trace.md"), "rb") as handle:
            assert handle.read() == (
                "- Pass 0: plan produced." + os.linesep
                + "- Pass 1: drafted.").encode()

    def test_bytes_are_written_by_replacing_the_name(self, tmp_path,
                                                     protected):
        target = tmp_path / "report.pdf"
        os.link(protected, target)
        json_store.write_bytes_atomic(str(target), b"%PDF-1.7\r\nbytes")
        assert target.read_bytes() == b"%PDF-1.7\r\nbytes"
        assert protected.read_text(encoding="utf-8") == PROTECTED


# ===========================================================================
# ---- AW2: a folder that is a link ------------------------------------------
# ===========================================================================

class TestAFolderThatIsALink:

    def test_a_run_folder_that_is_a_link_is_refused(self, output, tmp_path):
        run = _run()
        elsewhere = tmp_path / "elsewhere-dir"
        elsewhere.mkdir()
        _link_folder(output / str(run.run_id), elsewhere)

        with pytest.raises(OSError) as caught:
            write_run_artifacts(run)

        assert str(run.run_id) in str(caught.value)
        assert "is a link to somewhere else" in str(caught.value)
        assert sorted(os.listdir(elsewhere)) == []

    @pytest.mark.parametrize("sub", ["sources", "code"])
    def test_a_sub_folder_that_is_a_link_is_refused(self, output, tmp_path,
                                                    sub):
        run = _run()
        folder = output / str(run.run_id)
        folder.mkdir()
        elsewhere = tmp_path / "elsewhere-dir"
        elsewhere.mkdir()
        _link_folder(folder / sub, elsewhere)

        with pytest.raises(OSError, match="is a link to somewhere else"):
            write_run_artifacts(run)
        assert sorted(os.listdir(elsewhere)) == []

    def test_an_output_folder_that_is_a_link_is_the_user_s_choice(
            self, tmp_path, monkeypatch):
        real = tmp_path / "real-output"
        real.mkdir()
        _link_folder(tmp_path / "output", real)
        monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path / "output"))
        run = _run()

        write_run_artifacts(run)

        assert (real / str(run.run_id) / "report.md").is_file()


class TestNamedInPlace:

    def test_a_folder_is(self, tmp_path):
        (tmp_path / "a").mkdir()
        assert protected_paths.named_in_place(str(tmp_path / "a"))

    def test_a_folder_spelled_in_another_case_is(self, tmp_path):
        """Windows folds case, and a caller's spelling need not be the
        disk's; elsewhere the spelling IS the folder."""
        (tmp_path / "Folder").mkdir()
        spelled = str(tmp_path / ("folder" if sys.platform == "win32"
                                  else "Folder"))
        assert protected_paths.named_in_place(spelled)

    def test_a_folder_link_is_not(self, tmp_path):
        (tmp_path / "a").mkdir()
        _link_folder(tmp_path / "b", tmp_path / "a")
        assert not protected_paths.named_in_place(str(tmp_path / "b"))

    def test_a_folder_under_a_linked_parent_is(self, tmp_path):
        """Only the last step is asked about: the parent is the caller's."""
        (tmp_path / "a" / "c").mkdir(parents=True)
        _link_folder(tmp_path / "b", tmp_path / "a")
        assert protected_paths.named_in_place(str(tmp_path / "b" / "c"))


# ===========================================================================
# ---- AW3: report.pdf fetches nothing ----------------------------------------
# ===========================================================================

class _Weasy:
    """WeasyPrint as far as `_try_write_pdf` uses it, recording what it was
    handed."""

    def __init__(self):
        self.calls = []

    def HTML(self, string, url_fetcher=None):  # noqa: N802 - WeasyPrint's name
        self.calls.append({"string": string, "url_fetcher": url_fetcher})

        def write_pdf(target=None):
            # WeasyPrint's own contract: bytes with no target, and a write
            # to a target -- through whatever its name is -- with one.
            if target is None:
                return b"%PDF-1.7 x"
            with open(target, "wb") as handle:
                handle.write(b"%PDF-1.7 x")
            return None
        return types.SimpleNamespace(write_pdf=write_pdf)


@pytest.fixture
def weasy(mocker):
    fake = _Weasy()
    mocker.patch.dict(sys.modules, {
        "markdown": types.SimpleNamespace(markdown=lambda text: text),
        "weasyprint": fake})
    return fake


class TestThePdf:

    @pytest.mark.parametrize("url", [
        "file:///etc/passwd", "file:///C:/Users/me/.config/venastine/x.json",
        "http://169.254.169.254/latest/meta-data/",
        "https://example.org/pixel.png", "data:image/png;base64,AAAA"])
    def test_no_resource_is_fetched(self, tmp_path, weasy, url):
        output_writer._try_write_pdf('<link rel="attachment" href="x">',
                                     str(tmp_path))
        fetcher = weasy.calls[0]["url_fetcher"]
        assert fetcher is not None
        with pytest.raises(Exception):
            fetcher(url)

    def test_it_is_still_written(self, tmp_path, weasy):
        output_writer._try_write_pdf("# Report", str(tmp_path))
        assert (tmp_path / "report.pdf").read_bytes() == b"%PDF-1.7 x"

    def test_it_replaces_its_name(self, tmp_path, weasy, protected):
        os.link(protected, tmp_path / "report.pdf")
        output_writer._try_write_pdf("# Report", str(tmp_path))
        assert protected.read_text(encoding="utf-8") == PROTECTED


# ===========================================================================
# ---- AW4: a supplied folder that is a link -----------------------------------
# ===========================================================================

class TestASuppliedFolderThatIsALink:

    def _secret_folder(self, tmp_path):
        secret = tmp_path / "secret-dir"
        secret.mkdir()
        (secret / "notes.txt").write_text("a private note the model must "
                                          "not be handed", encoding="utf-8")
        return secret

    def test_it_is_not_read(self, output, tmp_path):
        run_id = uuid4()
        (output / str(run_id)).mkdir()
        _link_folder(output / str(run_id) / wanted_sources.SUPPLIED_DIR,
                     self._secret_folder(tmp_path))

        new, skipped = wanted_sources.load_supplied(
            wanted_sources.folder(run_id), {})

        assert new == []
        assert skipped == [{"name": wanted_sources.SUPPLIED_DIR, "why": (
            "the folder is a link to somewhere else, so nothing in it was "
            "read")}]

    def test_nor_under_a_run_folder_that_is_one(self, output, tmp_path):
        run_id = uuid4()
        secret = self._secret_folder(tmp_path)
        (secret / wanted_sources.SUPPLIED_DIR).mkdir()
        (secret / wanted_sources.SUPPLIED_DIR / "x.txt").write_text(
            "private", encoding="utf-8")
        _link_folder(output / str(run_id), secret)

        new, _ = wanted_sources.load_supplied(
            wanted_sources.folder(run_id), {})

        assert new == []

    def test_a_real_folder_is_read(self, output):
        """Control."""
        run_id = uuid4()
        path = wanted_sources.prepare_folder(run_id)
        with open(os.path.join(path, "paper.txt"), "w",
                  encoding="utf-8") as handle:
            handle.write("The supplied paper's text.")

        new, skipped = wanted_sources.load_supplied(path, {})

        assert [s.name for s in new] == ["paper.txt"]
        assert skipped == []
