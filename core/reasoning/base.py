"""
core/reasoning/base.py

Structured claim-level data model for the deep-research pipeline. This
REPLACES the earlier free-text PipelineContext/PassResult design -- Pass 5
(confidence tiering), gate D0 (claim-type routing), and D1/D2 (threshold and
retry-cap checks) all need to reason about individual claims, not a
concatenated paragraph of prior-pass prose. Passes that produce
structured output (2, 3a, 3b, 4) mutate Claim objects in place; passes
that produce free text (0, 1, 3c, final synthesis) populate the
corresponding PipelineRun fields directly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, fields
from typing import Literal, Optional, get_args
from uuid import UUID

ClaimType = Literal["factual", "synthesis", "speculative"]
ConfidenceTier = Literal["HIGH", "MEDIUM", "LOW", "UNVERIFIED", "UNVERIFIED_COVERAGE"]
GroundingStatus = Literal["grounded", "partial", "ungrounded"]

# ROADMAP_v2 §30. The Literals above are ANNOTATIONS -- dataclasses do
# not enforce them, and #75 is what that costs: `"Grounded"` scored a
# well-sourced claim 0.35/LOW where `"grounded"` gives 0.85/HIGH, and
# `"Ungrounded"` escaped the forced-UNVERIFIED rule to land LOW. Two
# modules need the vocabulary as DATA -- the payload boundary rejects a
# value outside it, the scorer coerces one that got through -- and a
# second hand-typed copy of a vocabulary is a second thing to keep in
# step. Derived from the Literal, beside the Literal.
CLAIM_TYPES = frozenset(get_args(ClaimType))
CLAIM_TIERS = ("HIGH", "MEDIUM", "LOW", "UNVERIFIED")
GROUNDING_STATUSES = frozenset(get_args(GroundingStatus))


@dataclass
class Claim:
    """One atomic, self-contained assertion extracted from Pass 1's raw
    response by Pass 2. Every later pass mutates fields on this same
    object rather than creating parallel data structures keyed by id.

    SERIALIZATION NOTE: EVERY `vars(c)` IN THE TREE serializes this object
    shallowly. That is correct only while every field below stays
    JSON-native (str / list / dict / float / int / None). If a
    nested-dataclass field is EVER added here, ALL of those sites must
    migrate to `dataclasses.asdict(c)` TOGETHER, not piecemeal -- hardening
    just one leaves the rest exposed and creates two different
    serialization mechanisms for the same object in the same codebase.

        grep -rn 'vars(c' --include='*.py' .

    Deliberately a GREP rather than a list. This note used to enumerate
    three sites -- orchestrator.py's passes, pipeline_storage and
    output_writer -- and §26 added two more in tui/app.py (show_claims and
    /copy claims) that fell out of it, and out of AGENTS.md's copy of the
    same list (audit #108). The TUI's failure would have been quieter than
    the persistence ones, since ClaimsScreen renders a repr into a cell and
    `json.dumps(..., default=str)` stringifies rather than raising -- which
    is precisely the "two different serialization mechanisms" outcome this
    note exists to prevent, arriving through the door the note did not
    cover. An enumeration that says ALL has to be complete to mean
    anything, and a new consumer in a new section will keep falling out of
    one.
    """

    id: str
    text: str
    type: ClaimType
    entities: list[str] = field(default_factory=list)
    source_span: str = ""
    # Populated by Pass 2 (ROADMAP_v3 §111, DG1): the ids of the claims this
    # one uses as premises. Only links to other claims of the run survive
    # Pass 2 (claim_graph.clean_edges, DG4). Every later pass is shown them
    # with the rest of the claim (DG5); what follows from them -- the
    # premise floor -- is derived when a view is drawn and never stored
    # here (DG6), because the tiers it is taken from change after Pass 5.
    depends_on: list[str] = field(default_factory=list)

    # Populated by Pass 3a (factual claims only -- synthesis/speculative
    # claims skip grounding entirely per the pipeline's gate D0 routing, so
    # these stay at their defaults for those claims).
    grounding_sources: list[dict] = field(default_factory=list)
    grounding_status: Optional[GroundingStatus] = None

    # Populated by Pass 3b (factual claims only, same reason as above).
    fallacies: list[str] = field(default_factory=list)
    contradictions: list[str] = field(default_factory=list)
    critic_severity: float = 0.0

    # Populated by Pass 4 (ALL claims, factual or not).
    assumption_flags: list[str] = field(default_factory=list)

    # Populated by Pass 2 in ensemble mode (ROADMAP §10). Lists the
    # 1-indexed candidate numbers that independently asserted this claim.
    # Empty/unused when ensemble mode is off.
    asserted_by_candidates: list[int] = field(default_factory=list)

    # Populated by Pass 5 (pure code, no LLM call) -- see confidence_scoring.py.
    confidence_tier: Optional[ConfidenceTier] = None
    score_breakdown: dict = field(default_factory=dict)

    # Populated by the D1/6a/6b/D2/fallback retry loop.
    revision_text: Optional[str] = None
    retry_count: int = 0
    # ROADMAP_v3 §105 (XR1). True when D2 ended this claim's revisions
    # because it ran out of rounds while still flagged. Its tier stays the
    # one Pass 6b scored; this field, with retry_count, is what records
    # that the rounds ran out. UNVERIFIED means only what Pass 5 means.
    loop_exhausted: bool = False

    # Populated by 6c (annotate) / fallback -- the actual final text and
    # confidence tag a claim carries into the merged output.
    final_text: Optional[str] = None
    annotation: Optional[str] = None


def resolve_by_id(claims: list) -> dict:
    """The pipeline's ONE claim-id resolution (ROADMAP_v2 §30, B6).

    There used to be two, and they disagreed. `_apply_grounding` and
    `_apply_critic` built `{c.id: c}` -- LAST wins -- while
    `_apply_assumption_flags` and `claim_by_id` used
    `next(c for c in claims if c.id == claim_id)` -- FIRST wins. With two
    claims sharing an id, driven against the real pipeline, that split one
    claim in half:

        text='first'   grounding=None       severity=0.0  flags=['a flag']
        text='second'  grounding='grounded' severity=0.4  flags=[]

    The first copy is then ungrounded-but-factual, so D1 flags it, and
    Pass 6a revises the copy that has no sources while the grounded one
    keeps them.

    §30 also rejects a duplicate id at Pass 2's boundary, which stops that
    payload arriving. This exists anyway, because the boundary only covers
    claims that came through Pass 2 -- §20's corrections and any future
    resume build claims without passing this way, and a disagreement that
    can only be reached by a path nobody has written yet is still a
    disagreement waiting.

    FIRST wins, matching what claim_by_id and Pass 6a's in-batch lookup
    already did and documented. The choice is arbitrary once ids are
    unique; having one is not.
    """
    resolved = {}
    for claim in claims:
        resolved.setdefault(claim.id, claim)
    return resolved


@dataclass
class PipelineRun:
    """
    Holds every pass's structured output for one query. `trace` is a
    running human-readable audit log -- what was flagged, why, what
    changed -- meant to be at least as trustworthy an artifact as the
    final report itself.
    """

    user_query: str
    # Set by stream_deep_research_pipeline() once a PipelineRunRecord is
    # created in storage; stays None in tests that bypass persistence.
    # ROADMAP §5 (pipeline persistence minimal core): the record lets a
    # run that fails mid-pipeline be inspected and (future) resumed.
    run_id: Optional[UUID] = None
    plan: dict = field(default_factory=dict)                  # Pass 0
    raw_response: str = ""                                     # Pass 1
    # E13/#77: one entry per SURVIVOR of ensemble Pass 1, in survivor
    # order -- {"candidate", "provider_name", "model", "chars", "text"}.
    # `text` is in-memory working data: pipeline_storage strips it when
    # persisting (the full texts live in the output directory's
    # 01_candidate_N.md files and in each candidate's own pass thread),
    # so the database carries metadata only. Empty for every run that
    # did not use ensemble mode -- raw_response alone is that run's
    # record, exactly as before this field existed.
    candidates: list[dict] = field(default_factory=list)
    claims: list[Claim] = field(default_factory=list)          # Pass 2, mutated by 3a/3b/4/5/6a/6b/6c
    completeness: dict = field(default_factory=dict)           # Pass 3c: {"gaps": [...], "coverage_score": ...}
    coverage_gaps: list[dict] = field(default_factory=list)    # Pass 5-derived: gaps tagged UNVERIFIED_COVERAGE
    assumptions: dict = field(default_factory=dict)            # Pass 4
    trace: list[str] = field(default_factory=list)
    # §25: tool calls that ran on a PRE-FLIGHT grant rather than a live
    # approval, one dict per call ({"pass", "tool", "params"}). Empty for
    # every run that granted nothing, which is every run by default.
    #
    # Authorization moved up-front, so accountability moves after: an
    # unattended ten-pass run is precisely where "the user said yes once"
    # needs a record of what that yes actually covered.
    granted_calls: list[dict] = field(default_factory=list)
    # §20: one record per finding the reviewer raised, carrying what it
    # proposed and what the human decided. Populated only on a run that
    # was reviewed, which is off by default (D9).
    #
    # A dict, not a dataclass, and deliberately: a nested dataclass field
    # here would require migrating EVERY vars(c)/vars(run) site to
    # asdict() in one change (see the Claim note above). It is also why
    # the reviewer's tier overrides are marked inside the existing
    # score_breakdown dict rather than in a new Claim field.
    subagent_reviews: list[dict] = field(default_factory=list)
    # §27 (T2): one entry per pass thread, {"pass": pass_id,
    # "thread_id": str}. Each pass runs in its own fresh thread -- a locked
    # invariant, since passes share distilled JSON and never raw history --
    # so §27 hides those threads from the picker. This is what keeps them
    # REACHABLE anyway: hiding a thread must not orphan it.
    #
    # A list[dict] for the same reason granted_calls and subagent_reviews
    # are: a nested dataclass here forces every vars(run)/vars(c) site to
    # asdict() in one change.
    pass_threads: list[dict] = field(default_factory=list)
    # §45 (SQ2/SQ8): one entry per URL this run actually retrieved text
    # from -- {"url", "title", "tool", "retrieved_at", "sha256", "chars",
    # "text"}. Populated from the live SourceCorpus once grounding has
    # finished; the corpus object itself stays inside the pipeline
    # generator.
    #
    # A list[dict] for the same reason granted_calls, subagent_reviews and
    # pass_threads are, and here the reason is sharper: the corpus IS a
    # dataclass, and putting it on this object directly is exactly the
    # nested-dataclass field the note on Claim above forbids.
    #
    # In-memory working data, like candidates[].text: pipeline_storage
    # names the fields it writes and this is not among them, so a run's
    # fetched pages reach output/<run_id>/sources/ and never the database.
    source_documents: list[dict] = field(default_factory=list)
    # ROADMAP_v3 §110 (AD1): the confidence constants this run was scored
    # with, `effective_confidence()` as the pipeline resolved it once at the
    # start. The annotated draft gives each flagged claim the reason the
    # report's "Where the evidence is thin" section gives it, and resolving
    # the settings again when the files are written would read whatever
    # they say by then. In-memory working data, like source_documents: not
    # persisted, and a resumed run resolves its own at its start.
    confidence_weights: dict = field(default_factory=dict)
    settings_history: list[dict] = field(default_factory=list)
    # ROADMAP_v3 §113. One record per question the run asked about the
    # sources it could not read, or would have asked (WT5); saved in the
    # resume point, so a resumed run never asks a point twice. And the
    # record wanted_sources.json holds (WT1), built at the end of the run.
    source_asks: list = field(default_factory=list)
    wanted_sources: dict = field(default_factory=dict)
    # ROADMAP_v3 §113 (WT2): a scout that stopped after Pass 1 on that
    # record. Its report is the list, and it ends 'scouted', to be resumed.
    scouted: bool = False
    # ROADMAP_v3 §112 (LG5-LG8): the papers the run read, what they cite
    # and what cites them -- `lineage.build`'s record, which lineage.json
    # holds. Built after Pass 1 while scholar_lookup is on, saved in every
    # later resume point, and read by no pass but 3c, while
    # completeness_lineage is on. `{}` is a run that built none.
    lineage: dict = field(default_factory=dict)
    # ROADMAP_v3 §111 (DG11, DG12). The conclusions sent through the 6a/6b
    # loop once more for a weak premise, {claim id: [premise ids]}
    # (claim_graph.to_recheck); {} when the run looked and found none; None
    # when it never looked, which is every run with recheck_conclusions off.
    # On the run and not on Claim, whose every field each later pass is sent
    # (vars(c)): a run with the setting off sends what it did before there was
    # one. Saved in every resume point, so a run looks once.
    rechecked: Optional[dict] = None
    # ROADMAP_v3 §115 (ME5). The study's knock-out arm this run is, by name
    # (core/reasoning/knockout.py), or None for the whole pipeline. Not a
    # column: the settings and every resume point carry it (ME8); the
    # output writer and the shown report read it here.
    knock_out: Optional[str] = None
    # (ME10) And the trial arm it is (core/reasoning/trial_arms.py), or None
    # for the pipeline as it ships.
    trial: Optional[str] = None
    final_report: str = ""
    # ROADMAP_v3 §108 (PW5): the run's calls, tokens and wall time, by pass
    # and then by model -- `usage_view.RunUsage.to_dict`'s form, refreshed
    # before every checkpoint. A dict for pass_threads' reason above; the
    # live tally is the pipeline's, and this is what it stores. `{}` is a
    # run whose totals were never kept.
    usage: dict = field(default_factory=dict)

    def log(self, message: str) -> None:
        self.trace.append(message)

    def claim_by_id(self, claim_id: str) -> Optional[Claim]:
        return resolve_by_id(self.claims).get(claim_id)


_CLAIM_FIELDS = frozenset(f.name for f in fields(Claim))
_AUTOLINK_RE = re.compile(r"https?://[^\s<>`]+")


def claim_from_dict(data: dict) -> Claim:
    """Reconstruct a Claim from a stored dict, ignoring unknown keys."""
    return Claim(**{k: v for k, v in data.items() if k in _CLAIM_FIELDS})


def one_line(text) -> str:
    """`text` collapsed onto one line so it cannot break Markdown lists or tables."""
    return " ".join(str(text or "").split())


def markdown_link(url: str) -> str:
    """`url` as a safe Markdown autolink when valid, else a code span."""
    cleaned = one_line(url)
    if _AUTOLINK_RE.fullmatch(cleaned):
        return f"<{cleaned}>"
    return f"`{cleaned.replace('`', '')}`"


def append_section(report: str, text: str) -> str:
    """Append Markdown section `text` to `report` idempotently."""
    if not text:
        return report
    body = (report or "").rstrip()
    if body.endswith(text.rstrip()):
        return report
    return f"{body}\n\n{text}" if body else text
