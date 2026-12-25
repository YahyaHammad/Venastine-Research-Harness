"""Compare completed runs without rerunning the research pipeline."""

from __future__ import annotations

import re
from collections.abc import Callable
from fractions import Fraction
from itertools import combinations

from core.client import embedding_origin
from core.reasoning import pipeline_storage, resume
from core.reasoning.base import CLAIM_TIERS
from core.reasoning.run_settings import origin_digest, render
from core.reasoning.source_scoring import cosine, make_scorer
from safety.policy_enforcement import redact_diagnostic_text

MIN_COSINE = 0.85
_NUMBERS = re.compile(r"(?<!\w)[+\-−]?\d+(?:[.,]\d+)*(?:\s*%)?")
_NEGATION = re.compile(r"\b(?:no|not|never|without)\b|n['’]t\b", re.I)
_CLAUSE = re.compile(r"[;!?]|\.(?!\d)|\b(?:but|whereas|while|however)\b", re.I)
_URL = re.compile(r"https?://[^\s<>\"'\x60]+", re.I)
_BOUNDS = re.compile(r"(?P<bound>\b(?:at least|at most|no more than|no less than|"
                     r"more than|less than|under|over|up to)\s+|(?:[<>]=?|[≥≤])\s*)$", re.I)
_BOUND_KIND = {"at least": ">=", "no less than": ">=", "at most": "<=",
               "no more than": "<=", "up to": "<=", "more than": ">",
               "over": ">", "less than": "<", "under": "<", "≥": ">=", "≤": "<="}
_TIERS = frozenset(CLAIM_TIERS)
_BASELINE = r"(?:original|initial|baseline|prior|previous)"
_COMPARISON_TARGET = r"(?:current|new|final|updated|resulting)"
_PERCENT = r"(?<![\w.,+-])(?P<amount>[0-9]{1,9}(?:\.[0-9]{1,8})?)\s*%"
_COMPARATIVE_WORDS = r"larger|bigger|higher|greater|more|smaller|lower|less"
_COMPARATIVE = rf"(?P<direction>{_COMPARATIVE_WORDS})"
_CHANGE = (r"increas(?:e|ed|es)|ris(?:e|es)|rose|grew|grow(?:s)?|rais(?:e|ed|es)|"
           r"decreas(?:e|ed|es)|fall(?:s)?|fell|declin(?:e|ed|es)|"
           r"reduc(?:e|ed|es)|drop(?:ped|s)?|shrank|shrink(?:s)?|lower(?:ed|s)?")
_DIRECTION_WORD = re.compile(rf"\b(?:{_CHANGE}|{_COMPARATIVE_WORDS})\b", re.I)
_FORWARD = (
    re.compile(r"\b(?P<direction>" + _CHANGE + r")\s+(?:by\s+)?"
               + _PERCENT, re.I),
    re.compile(r"\b(?P<direction>" + _CHANGE + r")"
               r"(?:\s+(?!(?:and|or|but|while|whereas|than|by|to)\b)[\w-]+){1,4}"
               r"\s+by\s+" + _PERCENT, re.I),
    re.compile(_PERCENT + r"\s+" + _COMPARATIVE + r"\s+than\s+(?:the\s+)?"
               + _BASELINE + r"\b", re.I),
    re.compile(_PERCENT + r"\s+(?P<direction>increase|rise|growth|decrease|drop|decline|reduction)\b", re.I),
)
_REVERSE = re.compile(r"\b" + _BASELINE + r"\b(?:\s+[\w-]+){0,4}"
                      r"\s+(?:is|are|was|were)\s+" + _PERCENT + r"\s+" + _COMPARATIVE, re.I)
_DOWN = frozenset({"decrease", "decreased", "decreases", "fell", "decline", "declined",
                   "declines", "drop", "dropped", "drops", "reduce", "reduced", "reduces",
                   "reduction", "shrank", "shrink", "shrinks", "fall", "falls",
                   "smaller", "lower", "lowered", "lowers", "less"})
_CURRENT_TARGET = re.compile(r"^\s+than\s+(?:the\s+)?" + _COMPARISON_TARGET + r"\b", re.I)


class ComparisonError(ValueError):
    """The selected runs cannot produce a comparable report."""


def stored_run(run_id: str) -> dict:
    try:
        return pipeline_storage.load_pipeline_run(resume.find_stored_run(run_id))
    except (resume.RunNotFound, ValueError) as exc:
        raise ComparisonError(str(exc)) from exc


def settings_report(run_id: str) -> str:
    run = stored_run(run_id)
    history = run.get("settings_history") or []
    if not history:
        raise ComparisonError(f"No settings were recorded for research run {run['id']}.")
    return render(history).rstrip()


def _configuration(runs: list[dict], same_config: bool) -> str:
    recorded = [(run, attempt["settings"]) for run in runs
                for attempt in run.get("settings_history", ())]
    # A snapshot written before MCP capture has an unknown roster. Two newer
    # snapshots still have to agree even if the first selected run is older.
    if recorded:
        first_run, first = recorded[0]
        for run, settings in recorded[1:]:
            changed = sorted(key for key in (first.keys() | settings.keys()) - {"mcp_tools"}
                             if (key in first) != (key in settings) or first.get(key) != settings.get(key))
            if changed:
                raise ComparisonError(
                    f"Stored settings differ between attempts in {first_run['id']} "
                    f"and {run['id']} ({', '.join(changed)}).")
    known_tools = [(run, settings["mcp_tools"]) for run, settings in recorded
                   if "mcp_tools" in settings]
    if known_tools:
        first_run, first_tools = known_tools[0]
        for run, mcp_tools in known_tools[1:]:
            if mcp_tools != first_tools:
                raise ComparisonError(
                    f"Stored settings differ between attempts in {first_run['id']} "
                    f"and {run['id']} (mcp_tools).")
    if (all(run.get("settings_history") and run["settings_history"][0]["kind"] == "start"
            for run in runs) and all("mcp_tools" in settings for _, settings in recorded)):
        return "Matching settings recorded for every run."
    if same_config:
        return "Matching settings confirmed by you. Some attempts have incomplete settings history."
    raise ComparisonError(
        "Some runs have incomplete settings history. Add --same-config "
        "if you confirm that every selected run used the same settings.")


def redact_claim_data(text: str) -> str:
    """Apply diagnostic redaction and remove URL queries and fragments."""
    def redact_url(match: re.Match) -> str:
        url = match[0]
        return re.split(r"[?#]", url, maxsplit=1)[0]

    return _URL.sub(redact_url, redact_diagnostic_text(text))

def _claim_text(claim: dict) -> str:
    text = claim.get("final_text") or claim.get("revision_text") or claim["text"]
    return " ".join(redact_claim_data(text).split())


def _relative_change(text: str):
    inverse = _REVERSE.search(text)
    change = inverse or next((match for pattern in _FORWARD if (match := pattern.search(text))), None)
    if change is None:
        return None
    if inverse:
        tail = text[inverse.end():]
        if tail.strip(" ,") and not _CURRENT_TARGET.match(tail):
            # The rest of the clause can name a third quantity.
            return None
    direction = -1 if change["direction"].lower() in _DOWN else 1
    factor = 1 + direction * Fraction(change["amount"]) / 100
    if factor <= 0:
        return None
    return change.start("amount"), 1 / factor if inverse else factor


def _wording_checks(text: str) -> tuple:
    negated = []
    quantities = []
    for clause in _CLAUSE.split(text.casefold()):
        normalized = " ".join(clause.strip(" ,").split())
        if _NEGATION.search(clause):
            # Require the scope to agree when the embedding cannot tell what
            # a negation applies to. Keep the entire clause for that check.
            negated.append(normalized)
        numbers = list(_NUMBERS.finditer(clause))
        percentages = sum("%" in match[0] for match in numbers)
        relation = _relative_change(clause) if percentages == 1 else None
        if relation is None and (percentages > 1 or (percentages and _DIRECTION_WORD.search(clause))):
            quantities.append(("unresolved change", normalized))
        for match in numbers:
            if relation is not None and match.start() == relation[0]:
                quantities.append(("relative change", str(relation[1])))
                continue
            bound = _BOUNDS.search(clause[max(0, match.start() - 24):match.start()])
            value = "".join(match[0].split()).replace("−", "-").lstrip("+")
            operator = bound["bound"].strip() if bound else "literal"
            quantities.append((_BOUND_KIND.get(operator, operator), value))
    return tuple(quantities), tuple(sorted(negated))


def _confirm_destination(runs: list[dict], scorer, origin: str | None,
                         confirm: Callable[[str], bool] | None) -> None:
    digest = origin_digest(origin)
    recorded = set()
    for run in runs:
        history = run.get("settings_history") or []
        if not history or history[0]["kind"] != "start":
            recorded.add(None)
        for attempt in history:
            embedder = attempt["settings"].get("models", {}).get("embedder") or {}
            recorded.add((embedder.get("provider"), embedder.get("model"),
                          attempt.get("embedding_origin_digest")))
    if digest and recorded == {(scorer.provider_name, scorer.model, digest)}:
        return
    body = (f"Send redacted claim text to {scorer.provider_name} | {scorer.model}"
            f" ({origin or 'origin unknown'})? The recorded embedder differs or is unknown.")
    if confirm is None:
        raise ComparisonError(body + " Use --allow-embedding to confirm.")
    if not confirm(redact_claim_data(body)):
        raise ComparisonError("Comparison cancelled before sending claims.")
    if embedding_origin(scorer.provider_name) != origin:
        raise ComparisonError("The embedder origin changed during confirmation. Run the comparison again.")


def _pairs(edges: list[dict[int, float]], right_count: int) -> dict[int, int]:
    """Maximum cardinality, then maximum total cosine (Hungarian algorithm)."""
    left_count = len(edges)
    if not right_count or not any(edges):
        return {}
    if left_count > right_count:
        transposed: list[dict[int, float]] = [{} for _ in range(right_count)]
        for left, row in enumerate(edges):
            for right, score in row.items():
                transposed[right][left] = score
        return {left: right for right, left in _pairs(transposed, left_count).items()}

    # Missing edges are zero-cost assignments and are dropped from the result.
    # One extra valid edge is worth more than any improvement in cosine.
    scale = 10**12
    bonus = left_count * scale + 1
    costs = [{right + 1: -bonus - round(score * scale) for right, score in row.items()}
             for row in edges]
    row_price = [0] * (left_count + 1)
    col_price = [0] * (right_count + 1)
    owner = [0] * (right_count + 1)
    predecessor = [0] * (right_count + 1)
    for row in range(1, left_count + 1):
        owner[0] = row
        best = [float("inf")] * (right_count + 1)
        used = [False] * (right_count + 1)
        col = 0
        while owner[col]:
            used[col] = True
            active = owner[col]
            step = float("inf")
            next_col = 0
            for candidate in range(1, right_count + 1):
                if used[candidate]:
                    continue
                reduced = (costs[active - 1].get(candidate, 0)
                           - row_price[active] - col_price[candidate])
                if reduced < best[candidate]:
                    best[candidate] = reduced
                    predecessor[candidate] = col
                if best[candidate] < step:
                    step, next_col = best[candidate], candidate
            for candidate in range(right_count + 1):
                if used[candidate]:
                    row_price[owner[candidate]] += step
                    col_price[candidate] -= step
                else:
                    best[candidate] -= step
            col = next_col
        while col:
            previous = predecessor[col]
            owner[col] = owner[previous]
            col = previous
    return {row - 1: col - 1 for col, row in enumerate(owner[1:], 1)
            if row and col in costs[row - 1]}


def _ratio(count: int, total: int) -> str:
    return f"{count}/{total} ({count / total:.1%})" if total else "n/a (0 eligible)"


def compare(run_ids: list[str], *, same_config: bool = False,
            min_similarity: float = MIN_COSINE,
            confirm_embedding: Callable[[str], bool] | None = None) -> str:
    if len(run_ids) < 2:
        raise ComparisonError("Give at least two completed research run IDs.")
    if not 0 <= min_similarity <= 1:
        raise ComparisonError("Minimum similarity must be a number from 0 to 1.")
    runs = sorted((stored_run(run_id) for run_id in run_ids), key=lambda run: str(run["id"]))
    if len({run["id"] for run in runs}) != len(runs):
        raise ComparisonError("Select each research run only once.")
    for run in runs:
        if run["status"] != "complete":
            raise ComparisonError(f"Research run {run['id']} is {run['status']}. Select completed runs.")
    if any(run["user_query"] != runs[0]["user_query"] for run in runs[1:]):
        raise ComparisonError("Selected runs have different stored questions.")
    configuration = _configuration(runs, same_config)
    scorer = make_scorer()
    if scorer is None:
        raise ComparisonError("Set an embedder with /embedder before comparing runs.")

    entries = [sorted(((_claim_text(claim), claim) for claim in run["claims"]),
                      key=lambda entry: entry[0]) for run in runs]
    claims = [[claim for _, claim in group] for group in entries]
    texts = [[text for text, _ in group] for group in entries]
    origin = embedding_origin(scorer.provider_name)
    if any(texts):
        _confirm_destination(runs, scorer, origin, confirm_embedding)
    signatures = [[_wording_checks(text) for text in group] for group in texts]
    scorer.prime([text for group in texts for text in group], is_query=False,
                 expected_origin=origin)
    if not scorer.usable:
        raise ComparisonError(f"Could not embed the selected claims. {scorer.failed_reason}")
    vectors = [[scorer.vector(text, is_query=False) for text in group] for group in texts]
    if any(not vector or not any(vector) for group in vectors for vector in group):
        raise ComparisonError("The embedder returned a claim vector with no direction.")
    dimensions = {len(vector) for group in vectors for vector in group}
    if len(dimensions) > 1:
        raise ComparisonError("The embedder returned different vector dimensions across batches.")

    lines = [
        "Research run variance",
        configuration,
        f"Embedder {scorer.provider_name} | {scorer.model}. Minimum cosine {min_similarity:g}.",
        "Matches are approximate. Ambiguous numeric and negation pairs are excluded.",
    ]
    for index, (run, group) in enumerate(zip(runs, claims), start=1):
        lines.append(f"Run {index}  {run['id']}  ({len(group)} claims)")

    counts = [[1 for _ in group] for group in claims]
    lines.extend(("", "Pairwise claim overlap and tier agreement"))
    for left, right in combinations(range(len(runs)), 2):
        edges = []
        for i, first in enumerate(vectors[left]):
            candidates = {}
            for j, second in enumerate(vectors[right]):
                if signatures[left][i] != signatures[right][j]:
                    continue
                # Equal nonzero vectors have cosine 1 even when their
                # normalized dot product rounds just below that value.
                score = 1.0 if first == second else min(1.0, cosine(first, second))
                if score >= min_similarity:
                    candidates[j] = score
            edges.append(candidates)
        matches = _pairs(edges, len(vectors[right]))
        eligible = agreements = 0
        for i, j in matches.items():
            counts[left][i] += 1
            counts[right][j] += 1
            a = claims[left][i].get("confidence_tier")
            b = claims[right][j].get("confidence_tier")
            if a in _TIERS and b in _TIERS:
                eligible += 1
                agreements += a == b
        union = len(claims[left]) + len(claims[right]) - len(matches)
        lines.append(f"Runs {left + 1} and {right + 1}  "
                     f"overlap {_ratio(len(matches), union)}  "
                     f"tier agreement {_ratio(agreements, eligible)}")

    lines.extend(("", "Claims found in fewer than half the runs"))
    rare = [f"Run {r + 1} {claim['id']} ({count}/{len(runs)} runs)  {texts[r][i]}"
            for r, group in enumerate(claims)
            for i, claim in enumerate(group)
            if (count := counts[r][i]) * 2 < len(runs)]
    lines.extend(rare or ["None."])
    return "\n".join(lines)
