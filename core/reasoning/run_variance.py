"""Compare completed runs without rerunning the research pipeline."""

from __future__ import annotations

import re
from collections import deque
from fractions import Fraction
from itertools import combinations

from core.reasoning import pipeline_storage, resume
from core.reasoning.run_settings import render
from core.reasoning.source_scoring import cosine, make_scorer
from safety.policy_enforcement import redact_diagnostic_text

MIN_COSINE = 0.85
_NUMBERS = re.compile(r"(?<!\w)[+-]?\d+(?:[.,]\d+)*(?:\s*%)?")
_NEGATION = re.compile(r"\b(?:no|not|never|without)\b|n['’]t\b", re.I)
_TIERS = frozenset({"HIGH", "MEDIUM", "LOW", "UNVERIFIED"})
_BASELINE = r"(?:original|initial|baseline|prior|previous)"
_PERCENT = r"(?<![\w.,+-])(?P<amount>[0-9]{1,9}(?:\.[0-9]{1,8})?)\s*%"
_COMPARATIVE = r"(?P<direction>larger|bigger|higher|greater|more|smaller|lower|less)"
_FORWARD = (
    re.compile(r"\b(?P<direction>increas(?:e|ed|es)|rose|grew|decreas(?:e|ed|es)|fell|"
               r"declin(?:e|ed|es)|reduc(?:e|ed|es)|dropped|shrank)\s+(?:by\s+)?"
               + _PERCENT, re.I),
    re.compile(_PERCENT + r"\s+" + _COMPARATIVE + r"\s+than\s+(?:the\s+)?" + _BASELINE, re.I),
    re.compile(_PERCENT + r"\s+(?P<direction>increase|rise|growth|decrease|drop|decline|reduction)\b", re.I),
)
_REVERSE = re.compile(r"\b" + _BASELINE + r"\b(?:\s+[\w-]+){0,4}"
                      r"\s+(?:is|are|was|were)\s+" + _PERCENT + r"\s+" + _COMPARATIVE, re.I)
_DOWN = frozenset({"decrease", "decreased", "decreases", "fell", "decline", "declined",
                   "declines", "drop", "dropped", "reduce", "reduced", "reduces",
                   "reduction", "shrank", "smaller", "lower", "less"})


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
    if recorded:
        first_run, first = recorded[0]
        for run, settings in recorded[1:]:
            if settings != first:
                changed = sorted(key for key in first.keys() | settings.keys()
                                 if first.get(key) != settings.get(key))
                raise ComparisonError(
                    f"Stored settings differ between attempts in {first_run['id']} "
                    f"and {run['id']} ({', '.join(changed)}).")
    if all(run.get("settings_history") and run["settings_history"][0]["kind"] == "start"
           for run in runs):
        return "Matching settings recorded for every run."
    if same_config:
        return "Matching settings confirmed by you. Some attempts predate settings history."
    raise ComparisonError(
        "Some runs have incomplete settings history. Add --same-config "
        "if you confirm that every selected run used the same settings.")


def _claim_text(claim: dict) -> str:
    text = claim.get("final_text") or claim.get("revision_text") or claim["text"]
    return " ".join(redact_diagnostic_text(text).split())


def _wording_checks(text: str) -> tuple:
    numbers = list(_NUMBERS.finditer(text))
    literals = tuple(sorted(match[0].replace(" ", "") for match in numbers))
    negated = bool(_NEGATION.search(text))
    # A percent has a denominator. Only invert it when the wording identifies
    # the original value as the subject of the reverse comparison.
    inverse = _REVERSE.search(text)
    change = inverse or next((match for pattern in _FORWARD if (match := pattern.search(text))), None)
    if change is None or sum("%" in match[0] for match in numbers) != 1:
        return literals, negated, None
    direction = -1 if change["direction"].lower() in _DOWN else 1
    factor = 1 + direction * Fraction(change["amount"]) / 100
    if factor <= 0:
        return literals, negated, None
    other_numbers = tuple(sorted(match[0] for match in numbers
                                 if match.start() != change.start("amount")))
    return literals, negated, (other_numbers, 1 / factor if inverse else factor)


def _wording_matches(left: tuple, right: tuple) -> bool:
    numbers, negated, relation = left
    other_numbers, other_negated, other_relation = right
    if negated != other_negated:
        return False
    if relation is not None and other_relation is not None:
        return relation == other_relation
    return numbers == other_numbers


def _pairs(edges: list[list[int]]) -> dict[int, int]:
    """Largest one-to-one matching, with neighbors tried in similarity order."""
    left_to_right: dict[int, int] = {}
    right_to_left: dict[int, int] = {}
    for start in range(len(edges)):
        queue = deque([start])
        previous = {}
        end = None
        while queue and end is None:
            left = queue.popleft()
            for right in edges[left]:
                if right in previous:
                    continue
                previous[right] = left
                if right not in right_to_left:
                    end = right
                    break
                queue.append(right_to_left[right])
        while end is not None:
            left = previous[end]
            right_to_left[end] = left
            old_right = left_to_right.get(left)
            left_to_right[left] = end
            end = old_right
    return left_to_right


def _ratio(count: int, total: int) -> str:
    return f"{count}/{total} ({count / total:.1%})" if total else "n/a (0 eligible)"


def compare(run_ids: list[str], *, same_config: bool = False,
            min_similarity: float = MIN_COSINE) -> str:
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

    claims = [sorted(run["claims"], key=lambda claim: claim["id"]) for run in runs]
    texts = [[_claim_text(claim) for claim in group] for group in claims]
    signatures = [[_wording_checks(text) for text in group] for group in texts]
    scorer.prime([text for group in texts for text in group], is_query=False)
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
        "Matches are approximate. Numerals and explicit negation are checked.",
    ]
    for index, (run, group) in enumerate(zip(runs, claims), start=1):
        lines.append(f"Run {index}  {run['id']}  ({len(group)} claims)")

    counts = [[1 for _ in group] for group in claims]
    lines.extend(("", "Pairwise claim overlap and tier agreement"))
    for left, right in combinations(range(len(runs)), 2):
        edges = []
        for i, first in enumerate(vectors[left]):
            candidates = []
            for j, second in enumerate(vectors[right]):
                if not _wording_matches(signatures[left][i], signatures[right][j]):
                    continue
                score = cosine(first, second)
                if score >= min_similarity:
                    candidates.append((-score, j))
            edges.append([j for _, j in sorted(candidates)])
        matches = _pairs(edges)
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
