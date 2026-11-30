"""
test_claim_graph_page.py

ROADMAP_v3 §111 (DG8, DG9): `claim_graph.html`, the claims and what each
rests on drawn with the sources beneath them, unread sources labelled,
written by code beside the run's other artifacts and linked from report.md
and the annotated draft. Self-contained, and nothing on it runs but its own
script, pinned by hash.

Pure code, so every run here is built by hand.
"""

import base64
import hashlib
import html
import json
import logging
import os
import re
from uuid import UUID

import config
from core.reasoning import annotated_draft, claim_graph_page, output_writer
from core.reasoning.base import Claim, PipelineRun
from core.reasoning.claim_graph_page import FILENAME, POLICY, render

RUN_ID = UUID("00000000-0000-4000-8000-000000000111")


def _c(cid, tier="HIGH", on=(), kind="factual", sources=(), **fields):
    fields.setdefault("text", f"claim {cid}")
    return Claim(id=cid, type=kind, confidence_tier=tier,
                 depends_on=list(on), grounding_sources=list(sources),
                 **fields)


def _run(claims, **fields):
    run = PipelineRun(user_query="What holds?")
    run.run_id = RUN_ID
    run.claims = claims
    for key, value in fields.items():
        setattr(run, key, value)
    return run


def _between(page, start, end):
    at = page.index(start) + len(start)
    return page[at:page.index(end, at)]


def _data(page):
    return json.loads(_between(
        page, '<script type="application/json" id="graph-data">',
        "</script>"))


def _places(page):
    """id -> (x, y) of every node drawn."""
    return {m.group(1): (int(m.group(2)), int(m.group(3))) for m in re.finditer(
        r'<g class="node [^"]*" id="([ns]\d+)"[^>]*transform="translate\((\d+),(\d+)\)"',
        page)}


def _sha(text):
    return "sha256-" + base64.b64encode(
        hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii")


# ===========================================================================
# ---- DG9: nothing on the page runs but its own script ----------------------
# ===========================================================================

class TestWhatItWillNotRun:
    HOSTILE = '<img src=x onerror="alert(1)"></script><script>alert(2)</script>'

    def _hostile_page(self):
        return render(_run(
            [_c("c001", text=self.HOSTILE, sources=[
                {"url": "https://example.org/a", "title": self.HOSTILE}]),
             _c(self.HOSTILE, on=["c001"])],
            user_query=self.HOSTILE,
            wanted_sources={"sources": [
                {"url": "https://example.org/a", "reason": self.HOSTILE,
                 "cited_by": ["c001"]}]}))

    def test_model_and_page_text_is_escaped_everywhere(self):
        page = self._hostile_page()
        assert "<img" not in page
        assert page.count("<script") == 2
        assert html.escape(self.HOSTILE, quote=True) in page

    def test_the_data_block_cannot_end_its_script_and_still_reads_back(self):
        page = self._hostile_page()
        block = _between(page, 'id="graph-data">', "</script>")
        assert "<" not in block and ">" not in block and "&" not in block
        data = _data(page)
        assert data["claims"][0]["text"] == self.HOSTILE

    def test_the_policy_pins_the_page_s_own_style_and_script(self):
        page = self._hostile_page()
        style = _between(page, "<style>", "</style>")
        script = _between(page, "<script>", "</script>")
        assert f"style-src '{_sha(style)}'" in POLICY
        assert f"script-src '{_sha(script)}'" in POLICY
        assert f'content="{POLICY}"' in page

    def test_the_policy_allows_nothing_else(self):
        assert POLICY.startswith("default-src 'none'; ")
        assert "unsafe" not in POLICY
        assert "base-uri 'none'" in POLICY and "form-action 'none'" in POLICY

    def test_nothing_is_fetched_when_the_page_opens(self):
        page = render(_run([_c("c001", sources=[
            {"url": "https://example.org/a"}])]))
        for needle in ("src=", "<link", "<img", "<iframe", "@import",
                       "url(", "fetch(", "XMLHttpRequest", "innerHTML"):
            assert needle not in page, needle

    def test_only_an_http_or_https_url_becomes_a_link(self):
        page = render(_run([_c("c001", sources=[
            {"url": "javascript:alert(1)", "title": "a"},
            {"url": "data:text/html,x", "title": "b"},
            {"url": "https://example.org/ok", "title": "c"}])]))
        assert re.findall(r'href="([^"]*)"', page) == ["https://example.org/ok"]
        data = _data(page)
        assert [s["url"] for s in data["sources"]] == [
            None, None, "https://example.org/ok"]

    def test_a_link_opens_with_no_referrer(self):
        page = render(_run([_c("c001", sources=[
            {"url": "https://example.org/ok"}])]))
        assert 'href="https://example.org/ok" rel="noopener noreferrer"' in page


# ===========================================================================
# ---- DG8: what is drawn ------------------------------------------------------
# ===========================================================================

class TestTheDrawing:
    def test_sources_come_first_and_each_claim_right_of_what_it_rests_on(self):
        page = render(_run([
            _c("c001", sources=[{"url": "https://example.org/a"}]),
            _c("c002", on=["c001"]), _c("c003", on=["c002", "c001"])]))
        at = _places(page)
        assert at["s0"][0] < at["n0"][0] < at["n1"][0] < at["n2"][0]

    def test_a_claim_resting_on_nothing_is_in_the_first_claim_column(self):
        page = render(_run([_c("c001", sources=[{"url": "https://x.org/"}]),
                            _c("c002")]))
        at = _places(page)
        assert at["n0"][0] == at["n1"][0]

    def test_with_no_sources_the_claims_start_at_the_left(self):
        at = _places(render(_run([_c("c001"), _c("c002", on=["c001"])])))
        assert at["n0"][0] == 20

    def test_a_column_is_ordered_to_keep_links_short(self):
        """c004 rests on the third claim of the first column and c005 on the
        first, so c005 is drawn above c004 though it comes after it."""
        at = _places(render(_run([_c("c001"), _c("c002"), _c("c003"),
                                  _c("c004", on=["c003"]),
                                  _c("c005", on=["c001"])])))
        assert at["n4"][0] == at["n3"][0]
        assert at["n4"][1] < at["n3"][1]

    def test_a_source_cited_twice_is_drawn_once_with_both_links(self):
        """Once per normalized URL, the corpus's identity for a source."""
        page = render(_run([
            _c("c001", sources=[{"url": "https://example.org/a"}]),
            _c("c002", sources=[{"url": "HTTPS://Example.org/a#part"}])]))
        assert page.count('data-kind="source"') == 1
        assert page.count('class="edge source"') == 2

    def test_an_unread_source_is_drawn_and_labelled_with_why(self):
        url = "https://journal.example/paywalled"
        page = render(_run(
            [_c("c001", sources=[{"url": url}])],
            wanted_sources={"sources": [{"url": url, "reason": "refused access",
                                         "cited_by": ["c001"]}]}))
        assert 'class="node source unread"' in page
        assert "not read: refused access" in page
        assert 'class="edge source unread"' in page

    def test_an_unread_source_no_claim_cites_is_listed_under_the_drawing(self):
        page = render(_run(
            [_c("c001")],
            wanted_sources={"sources": [{"url": "https://gone.example/x",
                                         "reason": "gone", "cited_by": []}]}))
        listed = page[page.index("Could not be read, and no claim cites them"):]
        assert "https://gone.example/x" in listed
        assert "(not read: gone)" in listed
        assert 'data-kind="source"' not in page

    def test_a_title_from_the_run_s_documents_names_a_source(self):
        page = render(_run(
            [_c("c001", sources=[{"url": "https://example.org/a"}])],
            source_documents=[{"url": "https://example.org/a",
                               "title": "The paper"}]))
        assert ">The paper<" in page

    def test_a_supplied_file_is_named_and_not_linked(self):
        page = render(_run([_c("c001", sources=[
            {"url": "supplied/paper.pdf"}])]))
        assert "a file you supplied" in page
        assert 'href="supplied' not in page

    def test_a_claim_above_its_floor_wears_a_badge_and_its_link_is_marked(self):
        page = render(_run([_c("c001", "LOW"), _c("c002", "HIGH", ["c001"])]))
        assert ">rests on LOW at c001</text>" in page
        assert 'class="edge premise weaker" data-from="n0" data-to="n1"' in page

    def test_a_link_inside_a_cycle_is_marked(self):
        page = render(_run([_c("c001", on=["c002"]), _c("c002", on=["c001"])]))
        assert page.count("premise cycle") == 2
        assert page.count(">in a cycle of premises</text>") == 2

    def test_a_link_between_candidates_is_marked(self):
        page = render(_run([
            _c("c001", asserted_by_candidates=[1]),
            _c("c002", on=["c001"], asserted_by_candidates=[2])]))
        assert 'class="edge premise other"' in page
        assert html.escape("rests on another candidate's claim") in page

    def test_every_claim_has_a_row_with_its_floor_and_sources(self):
        page = render(_run(
            [_c("c001", "LOW", sources=[{"url": "https://example.org/a",
                                         "title": "A"}]),
             _c("c002", "HIGH", ["c001"])]))
        table = page[page.index("<h2>Every claim</h2>"):]
        assert "premise floor: LOW at c001; this claim is HIGH, above it" \
            in table
        assert '<a href="https://example.org/a"' in table

    def test_the_script_s_data_matches_the_drawing(self):
        data = _data(render(_run([
            _c("c001", sources=[{"url": "https://example.org/a"}]),
            _c("c002", on=["c001"])])))
        assert data["claims"][1]["premises"] == [0]
        assert data["claims"][0]["dependents"] == [1]
        assert data["claims"][0]["sources"] == [0]
        assert data["sources"][0]["cited_by"] == [0]

    def test_the_summary_counts_what_is_drawn(self):
        page = render(_run([_c("c001", "LOW"), _c("c002", "HIGH", ["c001"]),
                            _c("c003", on=["c004"]), _c("c004", on=["c003"])]))
        assert ("4 claims, 3 resting on other claims; 0 sources cited, 0 not "
                "read in full. 1 claim is tiered above the weakest claim "
                "beneath them. 1 cycle of premises is reported, and no floor "
                "is taken through it.") in page

    def test_the_same_run_draws_the_same_page(self):
        def build():
            return render(_run([
                _c("c001", sources=[{"url": "https://b.org/"}]),
                _c("c002", sources=[{"url": "https://a.org/"}]),
                _c("c003", on=["c002", "c001"])]))
        assert build() == build()

    def test_a_run_with_no_claims_says_so(self):
        page = render(_run([]))
        assert "Pass 2 extracted no claims" in page
        assert '<svg id="graph"' not in page

    def test_dark_is_the_default_whatever_the_system_prefers(self):
        """The owner's choice: dark unless the reader picks light."""
        page = render(_run([_c("c001")]))
        assert '<html lang="en" data-theme="dark">' in page
        style = _between(page, "<style>", "</style>")
        assert style.lstrip().startswith(":root{color-scheme:dark;--bg:#161615")
        assert ':root[data-theme="light"]{color-scheme:light;--bg:#fafaf7' \
            in style
        assert "prefers-color-scheme" not in page

    def test_the_switch_is_hidden_until_the_script_can_work_it(self):
        page = render(_run([_c("c001")]))
        assert '<button id="theme" type="button" hidden>Light mode</button>' \
            in page
        script = _between(page, "<script>", "</script>")
        assert "toggle.hidden = false" in script
        # Storage can be refused (a private window, a file page some
        # browsers sandbox): reading and writing the choice must not stop
        # the rest of the script.
        for call in ("localStorage.getItem", "localStorage.setItem"):
            line = next(ln for ln in script.splitlines() if call in ln)
            assert line.strip().startswith("try {"), line

    def test_a_page_with_no_claims_still_has_the_switch(self):
        page = render(_run([]))
        assert 'id="theme"' in page
        assert page.index("toggle.hidden = false") \
            < page.index('if (!svg || !panel)')

    def test_the_page_says_no_model_drew_it_and_no_tier_moved(self):
        page = render(_run([_c("c001")]))
        assert "not by a model" in page
        assert "no tier here was lowered for it" in page


# ===========================================================================
# ---- DG8: written beside the run, and linked --------------------------------
# ===========================================================================

def _write(tmp_path, monkeypatch, run):
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr(config, "REPORT_STYLE", "synthesis", raising=False)
    out = output_writer.write_run_artifacts(run)
    return {name: open(os.path.join(out, name), encoding="utf-8").read()
            for name in os.listdir(out) if os.path.isfile(os.path.join(out, name))}


class TestTheFiles:
    def test_every_run_writes_the_page(self, tmp_path, monkeypatch):
        run = _run([_c("c001", "LOW"), _c("c002", "HIGH", ["c001"])],
                   final_report="The report.")
        files = _write(tmp_path, monkeypatch, run)
        assert files[FILENAME] == render(run)

    def test_report_md_and_the_annotated_draft_link_it(self, tmp_path,
                                                       monkeypatch):
        files = _write(tmp_path, monkeypatch,
                       _run([_c("c001")], final_report="The report."))
        assert f"]({FILENAME})" in annotated_draft.LINK_LINE
        assert files["report.md"].startswith(annotated_draft.LINK_LINE)
        assert f"[{FILENAME}]({FILENAME})" in files[annotated_draft.FILENAME]

    def test_02_claims_json_carries_the_derived_floor(self, tmp_path,
                                                     monkeypatch):
        files = _write(tmp_path, monkeypatch, _run(
            [_c("c001", "LOW"), _c("c002", "HIGH", ["c001"]),
             _c("c003", on=["c004"]), _c("c004", on=["c003"]),
             _c("c005", "LOW", ["c001"])],
            final_report="r"))
        claims = json.loads(files["02_claims.json"])
        # A floor the claim is not above is a floor, and not "weaker".
        assert (claims[4]["premise_floor"], claims[4]["rests_on_weaker"]) \
            == ("LOW", False)
        assert claims[1]["depends_on"] == ["c001"]
        assert (claims[1]["premise_floor"], claims[1]["premise_path"],
                claims[1]["rests_on_weaker"]) == ("LOW", ["c001"], True)
        assert (claims[0]["premise_floor"], claims[0]["premise_path"],
                claims[0]["rests_on_weaker"],
                claims[0]["premise_cycle"]) == (None, [], False, [])
        assert claims[2]["premise_cycle"] == ["c003", "c004"]

    def test_the_floor_is_not_stored_on_the_claim(self, tmp_path, monkeypatch):
        run = _run([_c("c001", "LOW"), _c("c002", "HIGH", ["c001"])],
                   final_report="r")
        _write(tmp_path, monkeypatch, run)
        assert "premise_floor" not in vars(run.claims[1])

    def test_a_page_that_cannot_be_drawn_says_so_and_the_run_keeps_the_rest(
            self, tmp_path, monkeypatch, caplog):
        def broken(run):
            raise ValueError("boom")
        monkeypatch.setattr(claim_graph_page, "render", broken)
        with caplog.at_level(logging.WARNING):
            files = _write(tmp_path, monkeypatch,
                           _run([_c("c001")], final_report="The report."))
        assert "could not be drawn" in files[FILENAME]
        assert "ValueError" in files[FILENAME]
        assert "<script" not in files[FILENAME]
        assert "default-src 'none'" in files[FILENAME]
        assert files["report.md"].endswith("The report.")
        assert any("Claim graph not drawn" in r.getMessage()
                   for r in caplog.records)

    def test_a_scout_writes_no_page(self, tmp_path, monkeypatch):
        run = _run([], final_report="wanted list", scouted=True)
        files = _write(tmp_path, monkeypatch, run)
        assert FILENAME not in files
