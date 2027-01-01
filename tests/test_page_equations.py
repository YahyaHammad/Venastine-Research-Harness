"""
test_page_equations.py

ROADMAP_v3 §92, PT11 and PT12: an equation on a web page is read as the
symbols the page displays, and an empty table cell keeps its place.

Before it, `<math>` was dropped whole. "a Dp-brane (with p=3 for a 4-dim
universe)" reached the model as "a D-brane (with for a -dim universe)", and
the row `Ours | 91.2 | 70.1`, its first number written as maths, as
`Ours | 70.1`: the recall under the accuracy.
"""

import pytest

from core.reasoning import source_scoring
from core.reasoning.source_corpus import SourceCorpus
from tools.builtin import _math_text, _page_text
from tools.builtin._page_text import html_document

BASE = "https://example.com/doc"


def _text(body):
    return html_document(f"<main>{body}</main>", BASE).text


def _math(inner, tex="", attrs=""):
    """As arXiv's converter writes one: the layout, then the TeX beside it."""
    return (f'<math class="ltx_Math" alttext="{tex}" {attrs}><semantics>'
            f'<mrow>{inner}</mrow><annotation encoding="application/x-tex">'
            f'{tex}</annotation></semantics></math>')


def _eq(inner):
    return _text(f"<p>{_math(inner)}</p>")


# ===========================================================================
# ---- What an equation reads as --------------------------------------------
# ===========================================================================

class TestWhatAnEquationReadsAs:

    def test_the_sentence_it_was_found_in(self):
        text = _text(
            f"<p>described by a D{_math('<mi>p</mi>', 'p')}-brane (with "
            f"{_math('<mi>p</mi><mo>=</mo><mn>3</mn>', 'p=3')} for a "
            f"{_math('<mn>4</mn>', '4')}-dim universe)</p>")
        assert text == "described by a Dp-brane (with p=3 for a 4-dim universe)"

    @pytest.mark.parametrize("inner, text", [
        ("<msup><mi>x</mi><mn>2</mn></msup>", "x^{2}"),
        ("<mi>x</mi><mn>2</mn>", "x 2"),
        ("<mn>2</mn><mi>x</mi>", "2x"),
        ("<mi>d</mi><mi>s</mi>", "ds"),
        ("<msub><mi>a</mi><mrow><mi>i</mi><mi>j</mi></mrow></msub>", "a_{ij}"),
        ("<msubsup><mi>s</mi><mn>10</mn><mn>2</mn></msubsup>", "s_{10}^{2}"),
        ("<msup><mi>p</mi><mo>′</mo></msup>", "p′"),
        ("<msup><mrow><mi>a</mi><mo>+</mo><mi>b</mi></mrow><mn>2</mn></msup>",
         "{a+b}^{2}"),
        ("<msup><mrow><mo>(</mo><mi>a</mi><mo>+</mo><mi>b</mi><mo>)</mo>"
         "</mrow><mn>2</mn></msup>", "(a+b)^{2}"),
        ("<msup><mrow><mo>(</mo><mi>a</mi><mo>)</mo><mo>(</mo><mi>b</mi>"
         "<mo>)</mo></mrow><mn>2</mn></msup>", "{(a)(b)}^{2}"),
        ("<mfrac><mn>1</mn><mn>2</mn></mfrac><mi>x</mi>", "(1)/(2)x"),
        ("<msqrt><mi>a</mi><mo>+</mo><mi>b</mi></msqrt>", "sqrt(a+b)"),
        ("<mroot><mi>x</mi><mn>3</mn></mroot>", "root_{3}(x)"),
        ("<munderover><mo>∑</mo><mrow><mi>i</mi><mo>=</mo><mn>1</mn></mrow>"
         "<mi>n</mi></munderover><msub><mi>x</mi><mi>i</mi></msub>",
         "∑_{i=1}^{n}x_{i}"),
        ("<munder><mi>min</mi><mi>θ</mi></munder><mi>L</mi>", "min_{θ}L"),
        ("<mover><mi>K</mi><mo>~</mo></mover>", "tilde(K)"),
        ("<mover><mi>x</mi><mo>→</mo></mover>", "vec(x)"),
        ("<mover><mi>r</mi><mo>˙</mo></mover>", "dot(r)"),
        ("<mover><mi>A</mi><mi>f</mi></mover>", "A^{f}"),
        ("<mi>sin</mi><mo>\u2061</mo><mi>x</mi>", "sin x"),
        ("<mi>f</mi><mo>\u2061</mo><mo>(</mo><mi>x</mi><mo>)</mo>", "f(x)"),
        ("<mi>log</mi><mi>x</mi>", "log x"),
        ("<mn>2</mn><mo>\u2062</mo><mi>x</mi>", "2x"),
        ("<mi>x</mi><mtext> if </mtext><mi>y</mi>", "x if y"),
        ("<mi>x</mi><mtext>\u00a0where\u00a0</mtext><mi>y</mi>", "x where y"),
        ("<mi>x</mi><mtext>, </mtext><mi>y</mi>", "x, y"),
        ("<mtext>a<br>b</mtext><mi>c</mi>", "ab c"),
        ("<mo>|</mo><mi>x</mi><mo>|</mo>", "|x|"),
        ("<mi>x</mi><mo>&lt;</mo><mi>y</mi><mo>></mo><mn>0</mn>", "x < y>0"),
        ("<mn>91.2</mn><mo>±</mo><mn>0.3</mn>", "91.2±0.3"),
        ("<mo>(</mo><mtable><mtr><mtd><mi>a</mi></mtd><mtd><mi>b</mi></mtd>"
         "</mtr><mtr><mtd><mi>c</mi></mtd><mtd><mi>d</mi></mtd></mtr>"
         "</mtable><mo>)</mo>", "(a, b; c, d)"),
        ("<mmultiscripts><mi>C</mi><mi>i</mi><mi>j</mi><mprescripts/>"
         "<mn>6</mn><mn>14</mn></mmultiscripts>", "_{6}^{14}C_{i}^{j}"),
        ("<mmultiscripts><mi>R</mi><none/><mi>i</mi><mi>j</mi><none/>"
         "</mmultiscripts>", "R^{i}_{j}"),
        ("<mfenced><mi>a</mi><mi>b</mi></mfenced>", "(a, b)"),
        ("<mstyle><mpadded><mi>x</mi></mpadded></mstyle>", "x"),
    ])
    def test_its_layout_is_written_out(self, inner, text):
        assert _eq(inner) == text

    @pytest.mark.parametrize("tags", [None, ["mi", "mi"]])
    def test_multiscripts_keep_scripts_without_full_tags(self, tags):
        assert _math_text.element("mmultiscripts", ["C", "i", "j"], tags) == "C_{i}^{j}"

    def test_multiscripts_keep_prescripts_with_short_tags(self):
        children = ["C", "i", "j", "", "6", "14"]
        tags = ["mi", "mi", "mi", "mprescripts"]
        assert _math_text.element("mmultiscripts", children, tags) == "_{6}^{14}C_{i}^{j}"

    def test_a_display_equation_in_its_table(self):
        """arXiv sets a numbered equation in a table of its own."""
        text = _text(
            "<p>so that</p><table class='ltx_equation'><tbody><tr>"
            "<td class='ltx_eqn_cell'></td><td>"
            + _math("<mi>E</mi><mo>=</mo><mi>m</mi><msup><mi>c</mi>"
                    "<mn>2</mn></msup>", "E=mc^2", "display='block'")
            + "</td><td class='ltx_eqn_cell'></td><td>(1)</td></tr></tbody>"
            "</table><p>holds.</p>")
        assert text == "so that\n\nE=mc^{2} |  | (1)\n\nholds."

    def test_a_link_around_one_is_marked(self):
        doc = html_document(
            f"<main><a href='/a'>{_math('<mi>x</mi>')}</a></main>", BASE)
        assert (doc.text, doc.links) == ("x[L1]", {1: "https://example.com/a"})


class TestWhatIsDisplayedIsWhatIsRead:

    def test_the_tex_beside_it_is_not_read(self):
        text = _text("<p>" + _math("<mi>x</mi>", "WRITTEN") + "</p>")
        assert text == "x"

    @pytest.mark.parametrize("inner", [
        "<annotation encoding='application/x-tex'>NOT SHOWN</annotation>",
        "<annotation-xml encoding='text/html'><p>NOT SHOWN</p>"
        "</annotation-xml>",
        "<mphantom><mi>NOT SHOWN</mi></mphantom>",
        "<mi hidden>NOT SHOWN</mi>",
        "<mrow aria-hidden='true'><mi>NOT SHOWN</mi></mrow>",
        "<mtext style='display: none'>NOT SHOWN</mtext>",
        "<mtext style='visibility:hidden'>NOT SHOWN</mtext>",
        "<mtext><span class='sr-only'>NOT SHOWN</span></mtext>",
        "<mtext><script>NOT SHOWN</script></mtext>",
        "<maction actiontype='tooltip'><mo></mo><mtext>NOT SHOWN</mtext>"
        "</maction>",
    ])
    def test_a_part_that_is_not_shown_is_not_read(self, inner):
        assert _eq(f"<mi>x</mi>{inner}<mo>=</mo><mn>1</mn>") == "x=1"

    @pytest.mark.parametrize("wrap", [
        "<div style='display:none'>{}</div>", "<span hidden>{}</span>",
        "<span class='sr-only'>{}</span>", "<nav>{}</nav>",
    ])
    def test_nor_an_equation_inside_something_hidden(self, wrap):
        shown = wrap.format(_math("<mtext>NOT SHOWN</mtext>"))
        assert _text(f"<p>Text.</p>{shown}<p>More.</p>") == "Text.\n\nMore."

    @pytest.mark.parametrize("attrs", [
        "hidden", "aria-hidden='true'", "style='display:none'"])
    def test_nor_an_equation_that_is_hidden_itself(self, attrs):
        assert _text("<p>Text." + _math("<mi>x</mi>", attrs=attrs)
                     + "</p>") == "Text."

    def test_a_hidden_part_keeps_its_place(self):
        """The top of a fraction is hidden: the bottom does not move up."""
        assert _eq("<mfrac><mphantom><mi>a</mi></mphantom><mi>b</mi></mfrac>"
                   ) == "()/(b)"
        assert _eq("<msubsup><mi>x</mi><mi hidden>i</mi><mn>2</mn></msubsup>"
                   ) == "x^{2}"

    def test_no_attribute_is_read(self):
        assert _eq("<mfenced open='READ' close='READ' separators='READ'>"
                   "<mi title='READ'>a</mi></mfenced>") == "(a)"


class TestAQuoteAroundOne:
    """`strip_markup` reads the held text before a quote is looked for, and
    took everything from a `<` to the next `>` for a tag."""

    PAGE = ("<p>For " + _math("<mi>x</mi><mo>&lt;</mo><mi>y</mi>")
            + " the result holds, and " + _math("<mi>q</mi><mo>></mo>"
                                                "<mn>0.1</mn>")
            + " it does not.</p>")

    def test_the_words_between_two_are_still_there(self):
        text = _text(self.PAGE)
        assert text == "For x < y the result holds, and q>0.1 it does not."
        assert source_scoring.strip_markup(text) == text

    def test_a_quote_of_them_is_found(self):
        corpus = SourceCorpus()
        text = _text(self.PAGE)
        corpus.hold(BASE, text, total=len(text))
        assert source_scoring._verify_quote("the result holds, and q>0.1",
                                            BASE, corpus) is True

    @pytest.mark.parametrize("text, left", [
        ("p<0.05 and q>0.1", "p<0.05 and q>0.1"),
        ("a <em>b</em> c", "a b c"), ("a<br/>b", "a b"),
        ("a<!-- x -->b", "a b"), ("a<?php x?>b", "a b"),
        ("a<SCRIPT>x</SCRIPT>b", "a b"),
    ])
    def test_a_tag_is_still_a_tag(self, text, left):
        assert source_scoring.strip_markup(text) == left

    def test_less_equal_and_double_less_stay_unsplit(self):
        assert _eq("<mi>x</mi><mo>&lt;=</mo><mi>y</mi>") == "x<=y"
        assert _eq("<mi>x</mi><mo>&lt;&lt;</mo><mi>y</mi>") == "x << y"
        page = ("<p>For " + _math("<mi>x</mi><mo>&lt;&lt;</mo><mi>y</mi>")
                + " and " + _math("<mi>a</mi><mo>&lt;=</mo><mi>b</mi>")
                + " with " + _math("<mi>z</mi><mo>></mo><mn>0</mn>")
                + ".</p>")
        text = _text(page)
        assert text == "For x << y and a<=b with z>0."
        assert source_scoring.strip_markup(text) == text


class TestAnyMarkup:

    def test_a_long_one_is_cut_and_says_so(self):
        text = _eq("<mi>a</mi><mo>+</mo>" * 3_000)
        assert text == ("a+" * 1_000) + _math_text.CUT
        assert len(text) == _math_text.MAX_CHARS + len(_math_text.CUT)

    def test_parts_nested_without_end_cost_what_one_equation_may(self):
        import time
        inner = "<msqrt>" * 3_500 + "<mi>x</mi>" * 40_000
        started = time.monotonic()
        text = _eq(inner)
        assert text.endswith(_math_text.CUT)
        assert time.monotonic() - started < 10

    def test_a_part_is_cut_before_it_reaches_the_one_around_it(self, mocker):
        """The bound that holds the cost, where the clock above cannot tell."""
        spy = mocker.spy(_math_text, "element")
        _eq("<msqrt>" * 5 + "<mi>x</mi>" * 9_000 + "</msqrt>" * 5)
        longest = max(len(text) for call in spy.call_args_list
                      for text in call.args[1])
        assert longest == _math_text.MAX_CHARS + 1

    @pytest.mark.parametrize("tag", [
        "mfrac", "mroot", "msup", "msubsup", "mmultiscripts", "munderover",
        "mover", "semantics", "maction", "mtable", "mtr", "unheard-of"])
    def test_too_few_parts_or_none_is_still_text(self, tag):
        assert isinstance(_math_text.element(tag, []), str)
        assert "x" in _math_text.element(tag, ["x"])

    def test_an_unclosed_equation_does_not_take_the_page(self):
        assert _text("<p>One <math><mi>x</mi> two</p><p>Three</p>"
                     ) == "One x two\n\nThree"
        assert _text("<div>One <math><mi>x</mi><p>Two</p><ul><li>Three</li>"
                     "</ul></div>") == "One x\n\nTwo\n\n- Three"

    def test_an_unclosed_equation_ends_before_the_next_table_cell(self):
        assert _text(
            "<table><tr><th>A</th><th>B</th></tr>"
            "<tr><td><math><mi>x</mi><td>99.2</tr></table>"
        ) == "A | B\nx | 99.2"

    def test_a_line_break_inside_one_does_not_break_the_line(self):
        assert _text("<p>One <math><mtext>a<br>b</mtext></math> two</p>"
                     ) == "One ab two"

    def test_a_page_that_ends_inside_one(self):
        doc = html_document("<main><p>One <math><msup><mi>x</mi><mn>2", BASE)
        assert doc.text == "One x^{2}"

    def test_a_page_s_own_control_characters_are_not_separators(self):
        assert _text("<p>a\x04b\x05c</p>") == "abc"


# ===========================================================================
# ---- Tables ------------------------------------------------------------------
# ===========================================================================

class TestACellKeepsItsPlace:

    @staticmethod
    def _table(*rows):
        return _text("<table>" + "".join(f"<tr>{row}</tr>" for row in rows)
                     + "</table>")

    def test_a_number_written_as_maths_is_in_its_column(self):
        assert self._table(
            "<th>Model</th><th>Accuracy</th><th>Recall</th>",
            f"<td>Ours</td><td>{_math('<mn>91.2</mn>', '91.2')}</td>"
            "<td>70.1</td>").split("\n") == [
                "Model | Accuracy | Recall", "Ours | 91.2 | 70.1"]

    def test_an_empty_cell_between_two(self):
        assert self._table(
            "<th>Model</th><th>Accuracy</th><th>Recall</th>",
            "<td>Base</td><td></td><td>65.3</td>").split("\n")[1] == (
                "Base |  | 65.3")

    def test_pretty_printed_and_spaced_empty_cells_leave_no_marks(self):
        pretty = _text(
            "<table>\n  <tr>\n    <th>Model</th>\n    <th>Accuracy</th>\n"
            "    <th>Recall</th>\n  </tr>\n  <tr>\n    <td>Base</td>\n"
            "    <td></td>\n    <td>65.3</td>\n  </tr>\n</table>")
        assert pretty == "Model | Accuracy | Recall\nBase |  | 65.3"
        spaced = self._table("<th>A</th><th>B</th><th>C</th>",
                             "<td>1</td><td> </td><td>3</td>")
        assert spaced == "A | B | C\n1 |  | 3"
        corners = _text("<table>\n<tr>\n<th></th>\n<th></th>\n<th>A</th>\n"
                        "</tr>\n</table>")
        assert corners == "|  | A"
        eqn = _text(
            "<table class='ltx_equation'>\n<tbody>\n<tr>\n"
            "<td class='ltx_eqn_cell'></td>\n"
            "<td>" + _math("<mi>E</mi><mo>=</mo><mi>m</mi><msup><mi>c</mi>"
                           "<mn>2</mn></msup>", "E=mc^2", "display='block'")
            + "</td>\n<td class='ltx_eqn_cell'></td>\n<td>(1)</td>\n"
            "</tr>\n</tbody>\n</table>")
        assert eqn == "E=mc^{2} |  | (1)"
        for out in (pretty, spaced, corners, eqn):
            for mark in (_page_text._CELL, _page_text._FIRST_CELL):
                assert mark not in out

    def test_nbsp_empty_cells_and_trailing_spacers(self):
        assert self._table("<th>A</th><th>B</th><th>C</th>",
                           "<td>1</td><td>&nbsp;</td><td>3</td>"
                           ) == "A | B | C\n1 |  | 3"
        assert self._table("<th>A</th><th>B</th>",
                           "<td>1</td><td>&nbsp;</td>") == "A | B\n1"
        assert self._table("<th>&nbsp;</th><th>&nbsp;</th><th>A</th>"
                           ) == "|  | A"
        assert self._table("<td>&nbsp;</td><td>Story</td><td>42</td>"
                           ) == "Story | 42"

    def test_a_cell_that_holds_only_a_picture(self):
        assert self._table("<td>a</td><td><img src='x'></td><td>b</td>"
                           ) == "a |  | b"

    def test_an_empty_corner_in_a_table_with_headings(self):
        """The commonest results table: nothing above the models' names."""
        assert self._table(
            "<th></th><th>Accuracy</th>", "<td>Ours</td><td>91.2</td>",
            "<td></td><td>65.3</td>").split("\n") == [
                "| Accuracy", "Ours | 91.2", "| 65.3"]
        assert self._table("<th></th><th></th><th>A</th>") == "|  | A"

    def test_a_layout_table_s_first_empty_cells_are_dropped(self):
        assert self._table("<td></td><td></td><td>Story</td><td>42</td>"
                           ) == "Story | 42"

    def test_empty_cells_at_the_end_are_dropped(self):
        assert self._table("<th>A</th><th>B</th>",
                           "<td>1</td><td></td><td> </td>") == "A | B\n1"

    def test_unclosed_rows_still_drop_trailing_empty_cells(self):
        assert _text(
            "<table><tr><th>A</th><th>B</th>"
            "<tr><td>1</td><td></td>"
            "<tr><td>2</td><td>3</td></table>"
        ) == "A | B\n1\n2 | 3"

    def test_a_row_of_empty_cells_is_nothing(self):
        assert self._table("<th>A</th><th>B</th>", "<td></td><td></td>",
                           "<td>1</td><td>2</td>") == "A | B\n\n1 | 2"

    def test_a_table_in_a_cell_does_not_move_the_row_around_it(self):
        assert self._table(
            "<td>a</td><td><table><tr><td>x</td><td>y</td></tr></table></td>"
            "<td>b</td>") == "a |\n\nx | y\n\nb"
        # A row whose first cell holds only a table has begun.
        assert self._table(
            "<th><table><tr><td>x</td></tr></table></th><th>b</th>"
            ) == "x\n\nb"

    def test_a_page_s_own_bars_are_text(self):
        assert _text("<p>|x| is ||y||</p>") == "|x| is ||y||"
        bars = _math("<mo>|</mo><mi>x</mi><mo>|</mo>")
        assert self._table(f"<td>{bars}</td><td>1</td>") == "|x| | 1"

    def test_cells_with_no_table_around_them(self):
        assert _text("<td>a</td><td>b</td>") == "a | b"


def test_the_marks_are_never_left_in_a_page():
    text = _text("<table><tr><th></th><th>A<p>b</p></th><td></td><td>c</td>"
                 "</tr></table>")
    for mark in (_page_text._CELL, _page_text._FIRST_CELL):
        assert mark not in text


def test_long_space_runs_in_prose_stay_linear():
    import time
    raw = "a" + (" " * 50_000) + "b"
    started = time.monotonic()
    assert _page_text._prose(raw) == raw
    assert time.monotonic() - started < 2


def test_mathml_table_skips_alignment_markers_and_hidden_rows():
    assert _eq(
        "<mtable><mtr><maligngroup/><mtd><mi>x</mi></mtd>"
        "<mtd><mo>=</mo><mn>1</mn></mtd></mtr></mtable>"
    ) == "x, =1"
    assert _eq(
        "<mtable><mtr><mtd><mi>a</mi></mtd></mtr>"
        '<mtr style="display:none"><mtd><mi>b</mi></mtd></mtr></mtable>'
    ) == "a"
    assert _eq(
        "<mtable><mtr><mtd><mi>a</mi></mtd><mtd></mtd>"
        "<mtd><mi>b</mi></mtd></mtr></mtable>"
    ) == "a, , b"


@pytest.mark.parametrize("row", ["mtr", "mlabeledtr"])
@pytest.mark.parametrize("hidden", [
    "<mphantom><mi>x</mi></mphantom>",
    "<mphantom/>",
    '<mtd style="display:none"><mi>x</mi></mtd>',
    "<mtd hidden/>",
])
def test_mathml_table_omits_hidden_children(row, hidden):
    assert _eq(
        f"<mtable><{row}><mtd><mi>a</mi></mtd>{hidden}"
        f"<mtd><mi>b</mi></mtd></{row}></mtable>"
    ) == "a, b"


def test_mathml_table_skips_empty_rows_but_keeps_blank_cells():
    assert _eq(
        "<mtable><mtr><mtd></mtd><mtd></mtd></mtr>"
        "<mtr><mtd><mi>a</mi></mtd><mtd/><mtd><mi>b</mi></mtd></mtr></mtable>"
    ) == "a, , b"
