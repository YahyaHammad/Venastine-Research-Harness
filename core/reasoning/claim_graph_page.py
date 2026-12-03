"""
core/reasoning/claim_graph_page.py

ROADMAP_v3 §111 (DG8, DG9). `claim_graph.html`: a run's claims, what each
rests on, and the sources beneath them -- the sources a claim cites that the
run could not read among them, drawn and labelled with why -- as one page
written by code from the finished run, beside its other artifacts. No model
draws it, so the same run draws the same page every time.

SELF-CONTAINED (DG8). The layout is computed here and drawn as inline SVG;
the styles and the one script are inline. Nothing is fetched when the page
is opened: no external file, font, image or script, so it opens offline and
tells no third party that a run was read. Sources sit in the first column,
each claim one column right of the deepest claim it rests on, and each
column is ordered to keep links short (two barycentre sweeps, ties kept in
claim order, so the order is the same on every draw). A table under the
drawing carries every claim's details, so the page says everything with the
script off.

WHAT IT WILL NOT RUN (DG9). Every string on the page that a model or a
fetched page wrote -- claim text and ids, source titles, URLs, failure
reasons -- is escaped, and a link is made only for an http or https URL. The
Content-Security-Policy allows the page's own style block and its own
script, each by its SHA-256, and nothing else: no other script, no load from
anywhere, no form, no base. A title such as `<script>` therefore reads as
text, and markup that somehow escaped the escaping still could not run. The
data the script reads is a JSON block, which a browser does not execute,
with `<`, `>` and `&` written as escapes so no string in it can end the
block. The script itself builds the side panel with `textContent` only.

Pure code, zero model calls.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import re
import textwrap
from urllib.parse import urlsplit

from core.reasoning import (
    claim_graph,
    thin_evidence,
    wanted_sources,
    workspace_evidence,
)
from core.reasoning.source_corpus import normalize_url

FILENAME = "claim_graph.html"

_WIDTH = 250          # every node's width
_CLAIM_HEIGHT = 62
_SOURCE_HEIGHT = 48
_PITCH = 76           # one row, claims and sources alike
_GAP = 96             # between columns, where the links run
_PAD = 20
_CHARS = 38           # characters on one line of a node

_LINK = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_TIERS = ("HIGH", "MEDIUM", "LOW", "UNVERIFIED")

_STYLE = """
:root{color-scheme:dark;--bg:#161615;--fg:#e8e8e3;--muted:#a3a39b;
--line:#55554f;--panel:#1f1f1d;--high:#6cc28f;--high-bg:#1c3326;
--medium:#7aa7e6;--medium-bg:#1b2a40;--low:#e0a54a;--low-bg:#3a2c14;
--unverified:#ec7a70;--unverified-bg:#3d1f1c;--none:#a3a39b;--none-bg:#2a2a27;
--source:#b8b8b0;--source-bg:#262624;--cycle:#b48ae6;--weaker:#ff7b6e}
:root[data-theme="light"]{color-scheme:light;--bg:#fafaf7;--fg:#1d1d1b;
--muted:#66665f;--line:#bdbdb5;--panel:#fff;--high:#2f7d4f;--high-bg:#e3f1e8;
--medium:#2c62a8;--medium-bg:#e2ebf7;--low:#9c620f;--low-bg:#f7ecd8;
--unverified:#b3392f;--unverified-bg:#f7e1df;--none:#77776f;--none-bg:#eeeeea;
--source:#55554f;--source-bg:#f3f3ef;--cycle:#7a4bb0;--weaker:#c0392b}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
font:14px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{padding:16px 20px 40px}
h1{font-size:20px;margin:0 0 4px}
.top{display:flex;align-items:baseline;justify-content:space-between;gap:12px}
#theme{border:1px solid var(--line);border-radius:6px;background:var(--panel);
color:var(--fg);font:inherit;font-size:12px;padding:3px 10px;cursor:pointer}
h2{font-size:16px;margin:24px 0 8px}
p{margin:0 0 8px;max-width:90ch}
.muted{color:var(--muted)}
.legend{display:flex;flex-wrap:wrap;gap:6px 18px;font-size:12px;
color:var(--muted);margin:8px 0 12px;padding:0;list-style:none}
.key{display:inline-block;width:14px;height:12px;border-radius:3px;
vertical-align:-2px;margin-right:5px;border:1.5px solid var(--line)}
.key.line{height:0;border-width:2px 0 0;border-radius:0;vertical-align:3px}
.canvas{overflow:auto;border:1px solid var(--line);border-radius:8px;
background:var(--panel);max-height:80vh}
svg{display:block}
svg text{fill:var(--fg);font-size:12px}
.node rect{stroke-width:1.5}
.node .id{font-weight:600}
.node .sub{fill:var(--muted);font-size:11px}
.node .badge{font-size:11px;font-weight:600}
.t-HIGH rect{fill:var(--high-bg);stroke:var(--high)}
.t-MEDIUM rect{fill:var(--medium-bg);stroke:var(--medium)}
.t-LOW rect{fill:var(--low-bg);stroke:var(--low)}
.t-UNVERIFIED rect{fill:var(--unverified-bg);stroke:var(--unverified)}
.t-none rect{fill:var(--none-bg);stroke:var(--none)}
.source rect{fill:var(--source-bg);stroke:var(--source)}
.source.unread rect{stroke:var(--unverified);stroke-dasharray:5 3}
.source.unread .sub{fill:var(--unverified)}
.source.workspace rect{stroke:var(--muted);stroke-dasharray:2 4}
.badge.weaker{fill:var(--weaker)}
.badge.cycle{fill:var(--cycle)}
.edge{fill:none;stroke:var(--line);stroke-width:1.4}
.edge.premise{stroke:var(--muted)}
.edge.unread{stroke:var(--unverified);stroke-dasharray:5 3}
.edge.workspace{stroke:var(--muted);stroke-dasharray:2 4}
.edge.other{stroke-dasharray:2 3}
.edge.cycle{stroke:var(--cycle)}
.edge.weaker{stroke:var(--weaker);stroke-width:2.2}
.k-high{background:var(--high-bg);border-color:var(--high)}
.k-medium{background:var(--medium-bg);border-color:var(--medium)}
.k-low{background:var(--low-bg);border-color:var(--low)}
.k-unverified{background:var(--unverified-bg);border-color:var(--unverified)}
.k-none{background:var(--none-bg);border-color:var(--none)}
.k-source{background:var(--source-bg);border-color:var(--source)}
.k-unread{background:var(--source-bg);border-color:var(--unverified);
border-style:dashed}
.k-workspace{border-color:var(--muted);border-top-style:dotted}
.k-premise{border-color:var(--muted)}
.k-weaker{border-color:var(--weaker)}
.k-other{border-color:var(--muted);border-top-style:dotted}
.k-cycle{border-color:var(--cycle)}
.node{cursor:pointer}
.node:focus{outline:none}
.node:focus rect,.node.picked rect{stroke-width:3}
svg.lit .node,svg.lit .edge{opacity:.15}
svg.lit .on{opacity:1}
svg.lit .up{opacity:.55}
#panel{position:fixed;right:16px;bottom:16px;z-index:2;
width:min(440px,calc(100vw - 32px));max-height:50vh;overflow:auto;
border:1px solid var(--line);border-radius:8px;background:var(--panel);
padding:10px 14px;box-shadow:0 6px 24px rgba(0,0,0,.25)}
#panel .close{float:right;border:0;background:none;color:var(--muted);
font-size:20px;line-height:1;cursor:pointer;padding:0 0 0 8px}
#panel h3{font-size:15px;margin:0 0 6px}
#panel ul{margin:4px 0 0;padding-left:20px}
.wide{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{text-align:left;vertical-align:top;padding:6px 8px;
border-bottom:1px solid var(--line);overflow-wrap:anywhere}
th{color:var(--muted);font-weight:600}
td ul{margin:0;padding-left:18px}
.notread{color:var(--unverified)}
a{color:var(--medium)}
"""

_SCRIPT = """
(function () {
  var root = document.documentElement, toggle = document.getElementById("theme");
  var key = "venastine-claim-graph-theme";
  function theme(name) {
    root.setAttribute("data-theme", name);
    toggle.textContent = name === "dark" ? "Light mode" : "Dark mode";
  }
  if (toggle) {
    var saved = null;
    try { saved = window.localStorage.getItem(key); } catch (e) { saved = null; }
    theme(saved === "light" ? "light" : "dark");
    toggle.hidden = false;
    toggle.addEventListener("click", function () {
      var next = root.getAttribute("data-theme") === "light" ? "dark" : "light";
      theme(next);
      try { window.localStorage.setItem(key, next); } catch (e) { return; }
    });
  }
  var data = JSON.parse(document.getElementById("graph-data").textContent);
  var svg = document.getElementById("graph");
  var panel = document.getElementById("panel");
  if (!svg || !panel) { return; }
  var nodes = svg.querySelectorAll(".node");
  var edges = svg.querySelectorAll(".edge");
  function each(list, fn) { for (var k = 0; k < list.length; k++) { fn(list[k]); } }
  function walk(start, key) {
    var seen = {}, todo = [start];
    while (todo.length) {
      var i = todo.pop();
      if (seen[i]) { continue; }
      seen[i] = true;
      var next = data.claims[i][key];
      for (var k = 0; k < next.length; k++) { todo.push(next[k]); }
    }
    return seen;
  }
  function add(parent, tag, text) {
    var el = document.createElement(tag);
    if (text !== undefined) { el.textContent = text; }
    parent.appendChild(el);
    return el;
  }
  function sourceItem(list, j) {
    var s = data.sources[j], li = add(list, "li");
    if (s.url && /^https?:\\/\\//i.test(s.url)) {
      var a = add(li, "a", s.label);
      a.href = s.url;
      a.rel = "noopener noreferrer";
    } else {
      li.textContent = s.label;
    }
    if (s.workspace) { add(li, "span", " (" + s.workspace + ")"); }
    if (s.unread) { add(li, "span", " (not read: " + s.unread + ")").className = "notread"; }
  }
  function begin() {
    panel.textContent = "";
    var close = add(panel, "button", "\u00d7");
    close.className = "close";
    close.setAttribute("aria-label", "Close");
    close.addEventListener("click", clear);
  }
  function clear() {
    svg.classList.remove("lit");
    each(nodes, function (el) { el.classList.remove("on", "up", "picked"); });
    each(edges, function (el) { el.classList.remove("on", "up"); });
    panel.hidden = true;
  }
  function light(lit, picked) {
    each(nodes, function (el) {
      var how = lit[el.id];
      if (how) { el.classList.add(how); }
      if (el.id === picked) { el.classList.add("picked"); }
    });
    each(edges, function (el) {
      var a = lit[el.getAttribute("data-from")], b = lit[el.getAttribute("data-to")];
      if (a && b) { el.classList.add(a === "on" && b === "on" ? "on" : "up"); }
    });
    svg.classList.add("lit");
  }
  function pickClaim(i) {
    clear();
    var below = walk(i, "premises"), above = walk(i, "dependents"), lit = {};
    for (var k in below) {
      lit["n" + k] = "on";
      var src = data.claims[k].sources;
      for (var j = 0; j < src.length; j++) { lit["s" + src[j]] = "on"; }
    }
    for (var m in above) { if (!lit["n" + m]) { lit["n" + m] = "up"; } }
    light(lit, "n" + i);
    var c = data.claims[i];
    begin();
    add(panel, "h3", c.head);
    add(panel, "p", c.text);
    for (var n = 0; n < c.lines.length; n++) { add(panel, "p", c.lines[n]); }
    if (c.sources.length) {
      add(panel, "p", "Sources:");
      var ul = add(panel, "ul");
      for (var q = 0; q < c.sources.length; q++) { sourceItem(ul, c.sources[q]); }
    }
    panel.hidden = false;
  }
  function pickSource(j) {
    clear();
    var s = data.sources[j], lit = {};
    lit["s" + j] = "on";
    for (var k = 0; k < s.cited_by.length; k++) {
      var above = walk(s.cited_by[k], "dependents");
      for (var m in above) { lit["n" + m] = m == s.cited_by[k] ? "on" : (lit["n" + m] || "up"); }
    }
    light(lit, "s" + j);
    begin();
    add(panel, "h3", "Source");
    var ul = add(panel, "ul");
    sourceItem(ul, j);
    add(panel, "p", "Cited by " + s.cited_ids.join(", ") + ".");
    panel.hidden = false;
  }
  function pick(el) {
    var i = el.getAttribute("data-i");
    if (el.getAttribute("data-kind") === "claim") { pickClaim(i); } else { pickSource(i); }
  }
  svg.addEventListener("click", function (event) {
    var el = event.target.closest(".node");
    if (el) { pick(el); } else { clear(); }
  });
  svg.addEventListener("keydown", function (event) {
    var el = event.target.closest(".node");
    if (el && (event.key === "Enter" || event.key === " ")) { event.preventDefault(); pick(el); }
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") { clear(); }
  });
})();
"""


def _digest(text: str) -> str:
    return "sha256-" + base64.b64encode(
        hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii")


#: The page's policy: its own style and script by hash, and nothing else.
POLICY = ("default-src 'none'; "
          f"style-src '{_digest(_STYLE)}'; "
          f"script-src '{_digest(_SCRIPT)}'; "
          "base-uri 'none'; form-action 'none'")


def _e(text) -> str:
    return html.escape(str(text), quote=True)


def _one_line(text) -> str:
    return " ".join(str(text or "").split())


def _clip(text: str, limit: int) -> str:
    text = _one_line(text)
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _wrap(text: str, count: int) -> list[str]:
    lines = textwrap.wrap(_one_line(text), _CHARS) or [""]
    if len(lines) > count:
        lines = lines[:count]
        lines[-1] = _clip(lines[-1] + " …", _CHARS)
    return lines


def link_target(url) -> str | None:
    """`url` when it may be a link on the page: http or https, no space,
    quote or angle bracket. Anything else is shown as text and not linked."""
    url = _one_line(url)
    return url if _LINK.fullmatch(url) else None


def _json(value) -> str:
    """JSON that cannot end the script block it sits in."""
    return (json.dumps(value, ensure_ascii=False)
            .replace("&", "\\u0026").replace("<", "\\u003c")
            .replace(">", "\\u003e"))


def _host(url: str) -> str:
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


class _Source:
    def __init__(self, url: str, title: str | None):
        self.url = url
        self.title = title
        self.unread = None
        self.workspace = False
        self.cited_by: list[int] = []

    @property
    def label(self) -> str:
        if self.workspace:
            return workspace_evidence.path_key(self.url)
        if self.title:
            return _one_line(self.title)
        if self.url.startswith(wanted_sources.SUPPLIED_PREFIX):
            return self.url
        return self.url or "?"

    def sub(self) -> str:
        if self.workspace:
            where = workspace_evidence.LABEL
        elif self.url.startswith(wanted_sources.SUPPLIED_PREFIX):
            where = "a file you supplied"
        else:
            where = _host(self.url) or _clip(self.url, 30)
        if self.unread:
            return f"{where} · not read: {_one_line(self.unread)}"
        return where


def _gather(run, claims):
    """Every source the claims cite, once each by normalized URL, in the
    order first cited, and for each claim the indexes of its sources."""
    titles = {}
    for document in getattr(run, "source_documents", None) or ():
        if isinstance(document, dict) and isinstance(document.get("url"), str):
            titles.setdefault(normalize_url(document["url"]),
                              document.get("title"))
    unread = {}
    for entry in (getattr(run, "wanted_sources", None) or {}).get(
            "sources", ()) or ():
        if isinstance(entry, dict) and isinstance(entry.get("url"), str):
            unread[normalize_url(entry["url"])] = entry.get("reason") or "not read"
    sources: list[_Source] = []
    by_key: dict = {}
    per_claim: list[list[int]] = []
    for index, claim in enumerate(claims):
        mine: list[int] = []
        for cited in getattr(claim, "grounding_sources", None) or ():
            if not isinstance(cited, dict):
                continue
            url = cited.get("url").strip() if isinstance(cited.get("url"),
                                                         str) else ""
            title = cited.get("title") if isinstance(cited.get("title"),
                                                     str) else None
            key = normalize_url(url) if url else ""
            if not key:
                if not title:
                    continue
                key = "title:" + _one_line(title)
            if key not in by_key:
                source = _Source(url, title or titles.get(key))
                source.unread = unread.get(key)
                source.workspace = workspace_evidence.is_workspace_source(cited)
                by_key[key] = len(sources)
                sources.append(source)
            at = by_key[key]
            if at not in mine:
                mine.append(at)
                sources[at].cited_by.append(index)
        per_claim.append(mine)
    uncited = [entry for entry in (getattr(run, "wanted_sources", None)
                                   or {}).get("sources", ()) or ()
               if isinstance(entry, dict) and not entry.get("cited_by")
               and isinstance(entry.get("url"), str)]
    return sources, per_claim, uncited


def _unique(claims) -> list:
    seen, out = set(), []
    for claim in claims or ():
        if isinstance(getattr(claim, "id", None), str) and claim.id not in seen:
            seen.add(claim.id)
            out.append(claim)
    return out


def _order(columns: dict, lower: dict, upper: dict) -> None:
    """Order each column, in place, by the mean row of its neighbours:
    forward on what a node rests on, back on what rests on it, forward
    again. A stable sort keeps claim order wherever the means tie."""
    def rows():
        return {key: row for column in columns.values()
                for row, key in enumerate(column)}

    def sweep(keys, neighbours):
        for number in keys:
            at = rows()
            column = columns[number]
            start = {key: row for row, key in enumerate(column)}

            def mean(key):
                found = [at[n] for n in neighbours.get(key, ()) if n in at]
                return sum(found) / len(found) if found else start[key]
            columns[number] = sorted(column, key=lambda k: (mean(k), start[k]))

    numbers = sorted(columns)
    sweep(numbers[1:], lower)
    sweep(list(reversed(numbers[:-1])), upper)
    sweep(numbers[1:], lower)


def render(run) -> str:
    """The claim graph page of `run`, as HTML (DG8, DG9)."""
    claims = _unique(getattr(run, "claims", None))
    graph = claim_graph.derive(claims)
    sources, per_claim, uncited = _gather(run, claims)
    index_of = {claim.id: at for at, claim in enumerate(claims)}

    columns: dict = {}
    lower: dict = {}
    upper: dict = {}
    for at, source in enumerate(sources):
        columns.setdefault(0, []).append(("s", at))
        upper[("s", at)] = [("n", i) for i in source.cited_by]
    for at, claim in enumerate(claims):
        node = graph[claim.id]
        columns.setdefault(node.depth, []).append(("n", at))
        lower[("n", at)] = ([("n", index_of[p.id]) for p in node.premises]
                            + [("s", j) for j in per_claim[at]])
        upper[("n", at)] = [("n", index_of[d]) for d in node.dependents]
    if columns:
        _order(columns, lower, upper)
    place = {}
    for x_at, number in enumerate(sorted(columns)):
        for row, key in enumerate(columns[number]):
            place[key] = (_PAD + x_at * (_WIDTH + _GAP), _PAD + row * _PITCH)
    width = (_PAD * 2 + len(columns) * (_WIDTH + _GAP) - _GAP) if columns else 0
    height = (_PAD * 2 + max(len(c) for c in columns.values()) * _PITCH
              - (_PITCH - _CLAIM_HEIGHT)) if columns else 0

    def height_of(key):
        return _SOURCE_HEIGHT if key[0] == "s" else _CLAIM_HEIGHT

    def curve(start, end, classes, frm, to):
        x1 = place[start][0] + _WIDTH
        y1 = place[start][1] + height_of(start) / 2
        x2 = place[end][0]
        y2 = place[end][1] + height_of(end) / 2
        bend = max(40.0, abs(x2 - x1) / 2)
        return (f'<path class="edge {classes}" data-from="{frm}" '
                f'data-to="{to}" d="M{x1:.0f} {y1:.0f} C{x1 + bend:.0f} '
                f'{y1:.0f} {x2 - bend:.0f} {y2:.0f} {x2:.0f} {y2:.0f}"/>')

    edges = []
    for at, claim in enumerate(claims):
        node = graph[claim.id]
        for j in per_claim[at]:
            kind = "source unread" if sources[j].unread else "source"
            if sources[j].workspace:
                kind += " workspace"
            edges.append(curve(("s", j), ("n", at), kind, f"s{j}", f"n{at}"))
        for premise in node.premises:
            p_at = index_of[premise.id]
            kind = ["premise"]
            if premise.other_candidates:
                kind.append("other")
            if node.cycle and premise.id in node.cycle:
                kind.append("cycle")
            if node.floor is not None and node.floor.above \
                    and node.floor.path[0] == premise.id:
                kind.append("weaker")
            edges.append(curve(("n", p_at), ("n", at), " ".join(kind),
                               f"n{p_at}", f"n{at}"))

    shapes = []
    for at, source in enumerate(sources):
        x, y = place[("s", at)]
        url = source.url or ""
        tip = " — ".join(part for part in (
            source.label, url if url != source.label else "",
            workspace_evidence.LABEL if source.workspace else "",
            f"not read: {_one_line(source.unread)}" if source.unread else "")
            if part)
        css = (" unread" if source.unread else "") + (" workspace" if source.workspace else "")
        shapes.append(
            f'<g class="node source{css}" '
            f'id="s{at}" data-i="{at}" data-kind="source" tabindex="0" '
            f'role="button" aria-label="{_e(tip)}" '
            f'transform="translate({x},{y})"><title>{_e(tip)}</title>'
            f'<rect width="{_WIDTH}" height="{_SOURCE_HEIGHT}" rx="7"/>'
            f'<text x="10" y="19">{_e(_clip(source.label, _CHARS))}</text>'
            f'<text class="sub" x="10" y="37">'
            f'{_e(_clip(source.sub(), _CHARS + 4))}</text></g>')
    data_claims = []
    for at, claim in enumerate(claims):
        node = graph[claim.id]
        x, y = place[("n", at)]
        tier = node.tier or "none"
        text = thin_evidence.published_text(claim)
        facts = " · ".join(part for part in (
            node.tier or "untiered", _one_line(claim.type or "")) if part)
        tip = f"{_one_line(claim.id)} {facts}: {_one_line(text)}"
        # A claim above its floor, or in a cycle, gives its last line to
        # saying so; the whole text is in the tooltip, the panel and the
        # table.
        badge = None
        if node.floor is not None and node.floor.above:
            badge = ("weaker", f"rests on {node.floor.tier} at "
                               f"{_one_line(node.floor.path[-1])}")
        elif node.cycle:
            badge = ("cycle", "in a cycle of premises")
        lines = _wrap(text, 1 if badge else 2)
        body = "".join(f'<text x="10" y="{36 + 15 * n}">{_e(line)}</text>'
                       for n, line in enumerate(lines))
        if badge:
            body += (f'<text class="badge {badge[0]}" x="10" y="51">'
                     f'{_e(_clip(badge[1], _CHARS))}</text>')
        shapes.append(
            f'<g class="node claim t-{tier}" id="n{at}" data-i="{at}" '
            f'data-kind="claim" tabindex="0" role="button" '
            f'aria-label="{_e(tip)}" transform="translate({x},{y})">'
            f'<title>{_e(tip)}</title>'
            f'<rect width="{_WIDTH}" height="{_CLAIM_HEIGHT}" rx="7"/>'
            f'<text x="10" y="18"><tspan class="id">'
            f'{_e(_clip(claim.id, 14))}</tspan><tspan class="sub" dx="6">'
            f'{_e(facts)}</tspan></text>{body}</g>')
        data_claims.append({
            "head": f"{_one_line(claim.id)} {facts}",
            "text": _one_line(text),
            "lines": [f"{label}: {value}" for label, value
                      in claim_graph.describe(node)],
            "premises": [index_of[p.id] for p in node.premises],
            "dependents": [index_of[d] for d in node.dependents],
            "sources": per_claim[at],
        })
    data = {"claims": data_claims, "sources": [
        {"label": s.label, "url": link_target(s.url),
         "unread": _one_line(s.unread) if s.unread else None,
         "workspace": workspace_evidence.LABEL if s.workspace else None,
         "cited_by": s.cited_by,
         "cited_ids": [_one_line(claims[i].id) for i in s.cited_by]}
        for s in sources]}

    return _page(run, claims, graph, sources, per_claim, uncited,
                 width, height, edges, shapes, data)


def _summary(claims, graph, sources) -> str:
    resting = sum(1 for c in claims if graph[c.id].premises)
    above = sum(1 for c in claims if graph[c.id].floor is not None
                and graph[c.id].floor.above)
    unread = sum(1 for s in sources if s.unread)
    loops = len(claim_graph.cycles(claims))
    line = (f"{len(claims)} claim{'' if len(claims) == 1 else 's'}, "
            f"{resting} resting on other claims; {len(sources)} "
            f"source{'' if len(sources) == 1 else 's'} cited, {unread} not "
            f"read in full. {above} "
            f"{'claim is' if above == 1 else 'claims are'} tiered above the "
            "weakest claim beneath them.")
    if loops:
        line += (f" {loops} {'cycle' if loops == 1 else 'cycles'} of "
                 f"premises {'is' if loops == 1 else 'are'} reported, and no "
                 "floor is taken through "
                 f"{'it' if loops == 1 else 'them'}.")
    return line


def _legend(claims, graph, sources) -> str:
    items = [("k-high", "HIGH"), ("k-medium", "MEDIUM"), ("k-low", "LOW"),
             ("k-unverified", "UNVERIFIED"), ("k-none", "untiered"),
             ("k-source", "source"), ("k-unread", "source not read in full"),
             ("k-premise line", "rests on"),
             ("k-weaker line", "the way down to a weaker claim")]
    if any(source.workspace for source in sources):
        items.append(("k-workspace line", "workspace context"))
    if any(p.other_candidates for c in claims for p in graph[c.id].premises):
        items.append(("k-other line", "rests on another candidate's claim"))
    if any(graph[c.id].cycle for c in claims):
        items.append(("k-cycle line", "a link inside a cycle"))
    return ('<ul class="legend">' + "".join(
        f'<li><span class="key {kind}"></span>{_e(words)}</li>'
        for kind, words in items) + "</ul>")


def _source_cell(source) -> str:
    return f"<li>{_source_html(source)}</li>"


def _source_html(source) -> str:
    target = link_target(source.url)
    label = _e(source.label)
    shown = (f'<a href="{_e(target)}" rel="noopener noreferrer">{label}</a>'
             if target else label)
    if source.workspace:
        shown += f" ({_e(workspace_evidence.LABEL)})"
    if source.unread:
        shown += (f' <span class="notread">(not read: '
                  f'{_e(_one_line(source.unread))})</span>')
    return shown


def _page(run, claims, graph, sources, per_claim, uncited, width, height,
          edges, shapes, data) -> str:
    run_id = _e(getattr(run, "run_id", "") or "")
    query = _one_line(getattr(run, "user_query", ""))
    rows = []
    for at, claim in enumerate(claims):
        node = graph[claim.id]
        rests = "".join(f"<li>{_e(label)}: {_e(value)}</li>"
                        for label, value in claim_graph.describe(node))
        cited = "".join(_source_cell(sources[j]) for j in per_claim[at])
        rows.append(
            f"<tr><td>{_e(_one_line(claim.id))}</td>"
            f"<td>{_e(node.tier or 'untiered')}</td>"
            f"<td>{_e(_one_line(claim.type or ''))}</td>"
            f"<td>{_e(_one_line(thin_evidence.published_text(claim)))}</td>"
            f"<td>{'<ul>' + rests + '</ul>' if rests else ''}</td>"
            f"<td>{'<ul>' + cited + '</ul>' if cited else ''}</td></tr>")
    drawing = (
        f'<div class="canvas"><svg id="graph" xmlns="http://www.w3.org/2000/svg" '
        f'width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        f'role="group" aria-label="Claims and sources">'
        + "".join(edges) + "".join(shapes) + "</svg></div>"
        if claims else "<p>Pass 2 extracted no claims, so there is nothing "
                       "to draw.</p>")
    unread_list = ""
    if uncited:
        unread_list = (
            "<h2>Could not be read, and no claim cites them</h2><ul>"
            + "".join(_source_cell(_uncited(entry)) for entry in uncited)
            + "</ul>")
    table = (
        "<h2>Every claim</h2><div class=\"wide\"><table><thead><tr><th>id</th><th>tier</th>"
        "<th>type</th><th>claim</th><th>rests on</th><th>sources</th></tr>"
        "</thead><tbody>" + "".join(rows) + "</tbody></table></div>"
        if claims else "")
    return (
        "<!doctype html>\n"
        '<html lang="en" data-theme="dark"><head><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{POLICY}">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>Claim graph {run_id}</title>"
        f"<style>{_STYLE}</style></head><body><main>"
        '<div class="top"><h1>Claim graph</h1>'
        '<button id="theme" type="button" hidden>Light mode</button></div>'
        + (f'<p class="muted">{_e(query)}</p>' if query else "")
        + f"<p>{_e(_summary(claims, graph, sources))}</p>"
        + "<p class=\"muted\">Drawn by code from the run's claims, not by a "
          "model. Which claim rests on which was extracted by Pass 2 and is "
          "shown, never scored: no tier here was lowered for it. Click a "
          "claim to light everything it rests on, and, fainter, what rests "
          "on it; Escape clears.</p>"
        + _legend(claims, graph, sources)
        + '<div id="panel" hidden></div>'
        + drawing + unread_list + table
        + f'<script type="application/json" id="graph-data">{_json(data)}'
          "</script>"
        + f"<script>{_SCRIPT}</script></main></body></html>\n")


def _uncited(entry) -> _Source:
    source = _Source(entry["url"].strip(), None)
    source.unread = entry.get("reason") or "not read"
    return source


def failure_page(reason: str) -> str:
    """What is written instead when the page cannot be drawn, so the links
    to it from report.md and the annotated draft still lead somewhere that
    says why (#81: degrade loudly, never fatally)."""
    return ("<!doctype html>\n"
            '<html lang="en"><head><meta charset="utf-8">'
            "<meta http-equiv=\"Content-Security-Policy\" "
            "content=\"default-src 'none'\">"
            "<title>Claim graph</title></head><body>"
            "<h1>Claim graph</h1><p>The claim graph could not be drawn for "
            f"this run ({_e(reason)}). The claims, with what each rests on, "
            "are in 02_claims.json and 01_annotated_draft.md.</p>"
            "</body></html>\n")
