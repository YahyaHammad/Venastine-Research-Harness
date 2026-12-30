"""
tools/builtin/_math_text.py

One line of text for an equation on a web page (ROADMAP_v3 §92, PT11).

WHY THIS EXISTS. `_page_text` dropped `<math>` whole, so "with p = 3 for a
4-dim universe" reached the model as "with for a -dim universe", and a table
whose numbers are written as maths lost them.

WHAT IS READ is what the page displays (the owner's choice): the symbols in
MathML's own layout elements, with the layout written out -- `x^{2}`,
`a_{i}`, `(a)/(b)`, `sqrt(x)`. Not the TeX a page may carry beside them, and
no attribute's text: one rule for every site. Without the layout, a squared x
and an x2 would read the same.

`_page_text` walks the page and calls `element` as each part of an equation
closes, with the text of its children in order. A child that is not shown
arrives as "", so a fraction whose top is hidden still has two parts.

PURE and total: any children in any number give a string, because a page's
markup is not ours.
"""

from __future__ import annotations

import re

#: How much of one equation is read. A longer one is cut there, and says so.
MAX_CHARS = 2_000
CUT = " [...]"

#: Elements that hold text and no layout.
TOKENS = frozenset({"mi", "mn", "mo", "ms", "mtext"})

# U+2061 to U+2064: apply-function, times, separator and plus, which a page
# carries and does not show. The first is worth a space: `sin x`.
_APPLY = "\u2061"
_INVISIBLE = dict.fromkeys(map(ord, "\u2062\u2063\u2064"))
_SPACES = re.compile(r"[ \t\f\v\r\n\u00a0]+")
_LESS = re.compile(r" ?(?<!<)((?><+))(?=[a-zA-Z/!?])")
_LAST_WORD = re.compile(r"[^\W\d_]+$")
_FIRST_WORD = re.compile(r"[^\W\d_]+")
_PRIMES = re.compile("['\u2032\u2033\u2034\u2057]+")

#: A mark over a symbol, by the characters pages use for it.
_ACCENTS = {
    "^": "hat", "\u02c6": "hat", "\u0302": "hat",
    "~": "tilde", "\u02dc": "tilde", "\u0303": "tilde",
    "\u00af": "bar", "\u203e": "bar", "\u0304": "bar", "\u0305": "bar",
    "\u2015": "bar",
    "\u2192": "vec", "\u20d7": "vec",
    "\u02d9": "dot", "\u0307": "dot", ".": "dot",
    "\u00a8": "ddot", "\u0308": "ddot",
}


def _token(tag: str, children: list) -> str:
    text = _SPACES.sub(" ", "".join(children).translate(_INVISIBLE))
    return text if tag == "mtext" else text.strip()


def _row(children: list) -> str:
    """Parts side by side, with a space only where two would read as one:
    `sin x`, `x 2`, but `2x` and `dx`."""
    out: list = []
    last = ""
    apply = False
    for part in children:
        if not part:
            continue
        if part == _APPLY:
            apply = True
            continue
        if last and last[-1].isalnum() and part[0].isalnum():
            before = _LAST_WORD.search(last[-40:])
            after = _FIRST_WORD.match(part[:40])
            if (apply or part[0].isdigit()
                    or (before and len(before.group()) > 1)
                    or (after and len(after.group()) > 1)):
                out.append(" ")
        out.append(part)
        last = part
        apply = False
    return "".join(out)


def _enclosed(text: str) -> bool:
    """Whether `text` is one pair of parentheses and what is inside it."""
    if not (text.startswith("(") and text.endswith(")")):
        return False
    depth = 0
    for at, char in enumerate(text):
        depth += (char == "(") - (char == ")")
        if depth == 0:
            return at == len(text) - 1
    return False


def _base(text: str) -> str:
    """What a script is attached to, in braces unless it is plainly one
    thing: `x^{2}`, `(a+b)^{2}`, `{a+b}^{2}`."""
    if len(text) <= 1 or text.isalnum() or _enclosed(text):
        return text
    return "{" + text + "}"


def _scripts(sub: str, sup: str) -> str:
    out = "_{" + sub + "}" if sub else ""
    if sup:
        out += sup if _PRIMES.fullmatch(sup) else "^{" + sup + "}"
    return out


def _at(children: list, index: int) -> str:
    return children[index].strip() if index < len(children) else ""


def _multiscripts(children: list, tags: list) -> str:
    """A base with scripts after it, and before it past `mprescripts`."""
    before, after = "", ""
    parts = [(child, tags[n] if n < len(tags) else "")
             for n, child in enumerate(children[1:], start=1)]
    split = next((n for n, (_, tag) in enumerate(parts)
                  if tag == "mprescripts"), len(parts))
    for side, group in (("after", parts[:split]),
                        ("before", parts[split + 1:])):
        for n in range(0, len(group), 2):
            sup = group[n + 1][0].strip() if n + 1 < len(group) else ""
            written = _scripts(group[n][0].strip(), sup)
            if side == "after":
                after += written
            else:
                before += written
    return before + _base(_at(children, 0)) + after


def element(tag: str, children: list, tags: list | None = None) -> str:
    """The text of one element of an equation, from its children's texts.

    `tags` are the children's own names, which only `mmultiscripts` needs."""
    if tag in TOKENS:
        return _token(tag, children)
    if tag in ("semantics", "maction"):
        # The first child is what is displayed; the rest describe it, or
        # wait for a click.
        return _at(children, 0)
    if tag == "mfrac":
        return f"({_at(children, 0)})/({_at(children, 1)})"
    if tag == "msqrt":
        return f"sqrt({_row(children)})"
    if tag == "mroot":
        return f"root_{{{_at(children, 1)}}}({_at(children, 0)})"
    if tag in ("msub", "munder"):
        return _base(_at(children, 0)) + _scripts(_at(children, 1), "")
    if tag == "mover" and _at(children, 1) in _ACCENTS:
        return f"{_ACCENTS[_at(children, 1)]}({_at(children, 0)})"
    if tag in ("msup", "mover"):
        return _base(_at(children, 0)) + _scripts("", _at(children, 1))
    if tag in ("msubsup", "munderover"):
        return _base(_at(children, 0)) + _scripts(_at(children, 1),
                                                  _at(children, 2))
    if tag == "mmultiscripts":
        return _multiscripts(children, tags or [])
    if tag == "mfenced":
        return f"({', '.join(c for c in children if c)})"
    if tag == "mtable":
        return "; ".join(c for c in children if c)
    if tag in ("mtr", "mlabeledtr"):
        if tags and len(tags) == len(children):
            children = [
                c for c, child_tag in zip(children, tags)
                if child_tag not in ("maligngroup", "malignmark")
            ]
        return ", ".join(children) if any(children) else ""
    return _row(children)


def finished(text: str) -> str:
    """A whole equation's text, tidied and cut at MAX_CHARS.

    A `<` stands apart from a tag-opening character after it: `x<y` reads as
    the start of a tag to a reader of text that may hold markup, as the quote
    check is, while `<=` and `<<` stay unsplit."""
    text = _SPACES.sub(" ", text.replace(_APPLY, " "))
    text = _LESS.sub(r" \1 ", text).strip()
    return text if len(text) <= MAX_CHARS else text[:MAX_CHARS] + CUT
