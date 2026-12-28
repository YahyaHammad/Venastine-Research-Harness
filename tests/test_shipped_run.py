"""
test_shipped_run.py

ROADMAP_v3 §115 (ME4, ME16): what a default research run sends a model and
how it scores, held to the change ledger (docs/changes/).

THE CHECK DRIVES THE REAL PIPELINE, as test_trial_arms.py does: every pass on
the real loop with its real prompt, and only the model scripted. What each
call was sent, and what Pass 5 makes of a grid of claims, is worked out as
named parts. Each part rests on a change (tests/shipped_run.json), and must be
what that change's entry says it shipped.

SO A REFACTOR PASSES AND A REWORDING DOES NOT. Nothing here reads the
source: a file moved, a function split or a prompt assembled another way
sends the same text. That is what no list of paths could tell apart.

A PART THAT MOVED is recorded with `python scripts/change_ledger.py ship`,
which runs `test_a_default_run_is_what_was_recorded` to work the parts out.
Do not edit a recorded value by hand.

WHAT IT DOES NOT SEE is in ROADMAP_v3 §115's gap register: chat, a mode or a
setting that ships off, what a tool returns, and code no scripted run reaches.
"""

import hashlib
import itertools
import json
import os
from types import SimpleNamespace
from uuid import UUID

import pytest

import config
import config_schema
import prompts.system_prompts as system_prompts
from core import config_loader
from core.client import ModelResponse, StreamToken
from core.reasoning import confidence_scoring, json_retry, orchestrator, source_scoring
from core.reasoning.base import Claim, PipelineRun
from core.reasoning.pipeline_storage import load_pipeline_run
from core.reasoning.source_corpus import SourceCorpus
from scripts import change_ledger
from tools.builtin import fetch_url
from tools.registry import registry

QUESTION = "What does the evidence say about Z?"

#: Every model pass, in the order the pipeline runs them.
PASS_ORDER = list(system_prompts.passes_source_files)

#: Passes that answer in JSON, so can be sent a correction.
JSON_PASSES = [p for p in PASS_ORDER if p not in ("Pass 1", "Final synthesis")]

#: What a run's settings record and a default run does not send or score by:
#: how long it waits, how much it may move over the network, how much of a
#: file a tool a pass is not offered may read, and what only a reviewer, a
#: subagent or the scholarly lookup uses, none of them in a default run. A
#: setting in neither this set nor the record fails the check, so a new one
#: is placed by whoever adds it.
NOT_A_PART = {
    "limits.model_call_max_retries", "limits.model_call_retry_base_delay_s",
    "limits.model_call_read_timeout_s", "limits.wanted_sources_wait_s",
    "limits.wanted_sources_retry_parallel", "limits.attended_approval_timeout_s",
    "limits.tool_compute_timeout_s", "limits.mcp_max_event_bytes",
    "limits.network_window_hours", "limits.network_limit_tools_mb",
    "limits.network_limit_provider_mb", "limits.network_limit_mcp_mb",
    "limits.max_read_lines", "limits.max_read_chars", "limits.max_file_size_bytes",
    "limits.max_image_bytes", "limits.max_review_findings",
    "limits.max_review_refinements", "limits.subagent_max_depth",
    "limits.subagent_max_parallel", "limits.model_context_windows",
    "limits.default_context_window",
    "source_policy.scholar_timeout_s", "source_policy.scholar_max_retries",
    "source_policy.scholar_retry_base_delay_s", "source_policy.scholar_cache_ttl_s",
    "source_policy.lineage_max_seeds", "source_policy.lineage_citers_per_seed",
    "source_policy.lineage_field_works", "source_policy.lineage_field_min_citers",
    "source_policy.lineage_group_min_share", "source_policy.lineage_group_min_works",
    "source_policy.lineage_nearby_groups",
}

#: Which of the ledger's four words each group of settings is.
SETTING_GROUPS = {"confidence": "score", "source_scoring": "score",
                  "source_policy": "score", "compaction": "pass", "limits": "pass"}

#: Tools a run is offered only when it has something for them to act on.
WHEN_THERE_IS_ONE = ("load_skill", "read_source")


def _value(thing) -> str:
    """A part's value: short things as they are, so a reviewer reads the
    change; anything longer as a digest."""
    text = json.dumps(thing, sort_keys=True, ensure_ascii=False, default=str)
    if len(text) <= 60:
        return text
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# The scripted model
# ---------------------------------------------------------------------------
# Of its own rather than test_knockout_arms.py's: an answer changed there for
# that file's sake would read here as a change to every run. What it answers
# reaches the inputs of the passes after it, so it gives each of them
# something of every kind to be told: a fallacy and a contradiction, a gap, a
# hidden premise, a claim that stays unsupported through every round, and a
# conclusion resting on it.

CLAIMS = [
    {"id": "C1", "text": "X is documented.", "type": "factual", "entities": ["X"],
     "source_span": "X is documented.", "depends_on": []},
    {"id": "C2", "text": "Y is claimed.", "type": "factual", "entities": ["Y"],
     "source_span": "Y is claimed.", "depends_on": []},
    {"id": "C3", "text": "Together they suggest Z.", "type": "synthesis", "entities": [],
     "source_span": "Together they suggest Z.", "depends_on": ["C1", "C2"]},
    {"id": "C4", "text": "Z may spread.", "type": "speculative", "entities": ["Z"],
     "source_span": "Z may spread.", "depends_on": ["C3"]},
]
DRAFT = "# What is known\n\nX is documented. Y is claimed.\n\n# What follows\n\nTogether they suggest Z. Z may spread."
SOURCE = {"url": "https://www.nature.com/articles/a-paper", "quote": "the passage that supports it",
          "similarity_score": 0.9, "authority_adjustment": 0.0, "authority_reason": ""}
GROUNDING = {"C1": {"claim_id": "C1", "sources": [SOURCE], "status": "grounded"},
             "C2": {"claim_id": "C2", "sources": [], "status": "ungrounded"}}
CRITIC = {"C1": {"claim_id": "C1", "fallacies": ["hasty generalisation"],
                 "contradictions": ["C2 says otherwise"], "severity": 0.2},
          "C2": {"claim_id": "C2", "fallacies": [], "contradictions": [], "severity": 0.0}}


def _asked(pass_input) -> list:
    """The ids of the claims a pass is asked about: its input's first list."""
    entries = json.JSONDecoder().raw_decode(pass_input, pass_input.index("["))[0]
    return [entry.get("claim", entry)["id"] for entry in entries]


def _answer(pass_id, pass_input) -> str:
    if pass_id == "Pass 1":
        return DRAFT
    if pass_id == "Final synthesis":
        return "The report."
    if pass_id == "Pass 0":
        return json.dumps({"key_entities_or_subjects": ["X", "Y"], "outline": ["a", "b"]})
    if pass_id == "Pass 2":
        return json.dumps(CLAIMS)
    if pass_id == "Pass 3c":
        return json.dumps({"coverage_score": 0.7, "gaps": ["What W does is not said."]})
    ids = _asked(pass_input)
    if pass_id == "Pass 3a":
        return json.dumps([GROUNDING[i] for i in ids])
    if pass_id == "Pass 3b":
        return json.dumps([CRITIC[i] for i in ids])
    if pass_id == "Pass 4":
        return json.dumps({"per_claim_flags": {"C4": ["assumes Z is stable"]} if "C4" in ids else {},
                           "hidden_premises": ["X and Y are alike"], "framing_issues": [],
                           "domain_gaps": []})
    if pass_id == "Pass 6a":
        return json.dumps([{"claim_id": i, "revised_text": f"{i}, revised."} for i in ids])
    if pass_id == "Pass 6b":
        return json.dumps({"grounding": [GROUNDING.get(i, dict(GROUNDING["C2"], claim_id=i)) for i in ids],
                           "critic": [CRITIC.get(i, dict(CRITIC["C2"], claim_id=i)) for i in ids]})
    raise AssertionError(f"no scripted answer for {pass_id!r}")


# ---------------------------------------------------------------------------
# What a run sends
# ---------------------------------------------------------------------------

#: What a pass answers before it answers well, in the run that is corrected:
#: JSON in prose, then JSON of the wrong shape, and nothing at all where prose
#: is wanted. Each is sent back in words of its own.
BAD_ANSWERS = {pass_id: ['"not the shape asked for"', "Here is what I found, in prose."]
               if pass_id in JSON_PASSES else [""] for pass_id in PASS_ORDER}


def _drive(bad_answers=None):
    """One run of the pipeline: its calls, each as (pass, system prompt, the
    messages the harness wrote, tool schemas), and its id. A pass gives what
    `bad_answers` has for it, last first, before what the script has."""
    calls = []
    bad = {pass_id: list(answers) for pass_id, answers in (bad_answers or {}).items()}

    def model(client, provider_name, model, messages, system_prompt, tool_schemas,
              temperature=None, effort=None):
        pass_id, _mark, prompt = system_prompt.partition(MARK)
        wrote = [m["content"] for m in messages if m.get("role") == "user"]
        calls.append((pass_id, prompt, wrote, tool_schemas))
        text = bad[pass_id].pop() if bad.get(pass_id) else _answer(pass_id, wrote[0])
        yield StreamToken(text_delta=text)
        yield StreamToken(final_response=ModelResponse(
            text=text, usage={"input_tokens": 1, "output_tokens": 1}))

    with pytest.MonkeyPatch.context() as patch:
        real = system_prompts.pass_prompt
        patch.setattr(system_prompts, "pass_prompt",
                      lambda pass_id, *a, **k: f"{pass_id}{MARK}{real(pass_id, *a, **k)}")
        patch.setattr("core.loop.api_initialization", lambda *a, **k: object())
        patch.setattr("core.loop.call_model_stream", model)
        events = list(orchestrator.stream_deep_research_pipeline(
            user_query=QUESTION, model="m", provider_name="TESTV1"))
    return calls, next(e.text for e in events if e.kind == "run_started")


#: Between a pass's name and its prompt, so the script knows which pass asks.
MARK = "\n[the pass above is being asked]\n"


def _sent() -> dict:
    """A run that goes well, one whose every pass is corrected, and one that
    asks about its claims one at a time, as a long list is."""
    plain, run_id = _drive()
    corrected, _id = _drive(BAD_ANSWERS)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(config, "RESEARCH_CLAIMS_PER_CALL", 1)
        batched, _id = _drive()

    parts, runs = {}, (plain, corrected, batched)
    for pass_id in PASS_ORDER:
        sent = [[call for call in calls if call[0] == pass_id] for calls in runs]
        assert all(sent), f"{pass_id} was not asked in every run"
        parts[f"prompt/{pass_id}"] = _value(
            sorted({prompt for calls in sent for _p, prompt, _m, _t in calls}))
        parts[f"pass/{pass_id} input"] = _value(
            [[messages for _p, _s, messages, _t in calls] for calls in sent])
    parts["pass/order"] = _value(
        [[pass_id for pass_id, _s, _m, _t in calls] for calls in runs])

    # Sorted: the order is the order modules were imported in, which in a
    # suite is whatever ran first.
    parts["pass/tools offered"] = _value(
        {pass_id: sorted(t["name"] for t in tools) for pass_id, _s, _m, tools in plain})
    schemas = {t["name"]: t for calls in runs for *_rest, tools in calls for t in tools}
    for name in WHEN_THERE_IS_ONE:
        schemas[name] = registry._tools[name].schema
    for name, schema in schemas.items():
        parts[f"wording/{name}"] = _value(schema)
    parts["pass/page_chars"] = _value(fetch_url.MAX_CONTENT_CHARS)
    parts.update(_settings(load_pipeline_run(UUID(run_id))["settings_history"][0]["settings"]))
    return parts


def _settings(recorded) -> dict:
    """What the run's own record says it was set to (ME1), by name."""
    parts = {}
    for group, kind in SETTING_GROUPS.items():
        for name, value in recorded[group].items():
            if f"{group}.{name}" not in NOT_A_PART:
                parts[f"{kind}/{group}.{name}"] = _value(value)
    for setting in system_prompts.SETTING_FILES:
        # Off, a setting is in no run's record; on, its words are in a prompt.
        # The switch is a part too, because one setting's words join a pass
        # only in a run with something for them to act on.
        parts[f"pass/{setting}"] = _value(getattr(config, setting.upper()))
    return parts


def _skill_catalog() -> str:
    """What a pass is told about the skills a person has, for one stand-in."""
    skill = SimpleNamespace(name="a-skill", description="What it is for.", category="group")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(config_loader, "_state", {"skills": {"a-skill": skill}, "agents": {}})
        return _value(config_loader.skill_catalog_text())


# ---------------------------------------------------------------------------
# How a run scores
# ---------------------------------------------------------------------------

def _source(url, similarity, authority):
    return {"url": url, "similarity": similarity, "authority": authority}


def _scored_claims() -> str:
    """Pass 5's verdict on every combination of what it reads."""
    rows = []
    grid = itertools.product(
        ("factual", "synthesis", "speculative", "Factual"),
        (None, "grounded", "partial", "ungrounded", "Grounded"),
        (0.0, 0.2, 0.45, 0.8, 1.0),
        (0, 1, 2),
        ((), ((0.9, 0.9),), ((0.6, 0.95), (0.3, 0.4)), ((0.1, 1.0),)),
        ((), (1,), (1, 2), (1, 2, 3)))
    for kind, status, severity, flags, sources, asserted in grid:
        claim = Claim(
            id="C1", text="A claim.", type=kind, grounding_status=status,
            critic_severity=severity, assumption_flags=["a premise"] * flags,
            asserted_by_candidates=list(asserted),
            grounding_sources=[_source("https://example.org/a", s, a) for s, a in sources])
        for scored in (False, True):
            tier, breakdown = confidence_scoring.score_claim(
                claim, ensemble_n=3 if asserted else 0, sources_scored=scored)
            rows.append([tier, breakdown["raw_score"], breakdown.get("contested"),
                         tier in confidence_scoring.FLAGGED_TIERS])
    return _value(rows)


def _scored_sources() -> str:
    """What the harness makes of a cited page, by where it is, how much of
    it the run read, whether the quote is on it, and the model's own say."""
    page = "The measured effect was two degrees over ten years. " * 6
    rows = []
    hosts = ("nature.com", "agency.gov", "council.gov.uk", "arxiv.org", "example.org",
             "example.com", "reddit.com", "pinterest.com", "notagov.com")
    for host, held, quote, similarity, adjustment in itertools.product(
            hosts, (False, True),
            ("The measured effect was two degrees", "It rained on the day", ""),
            (0.2, 0.9, "high"), (-0.5, 0.0, 0.5)):
        url = f"https://{host}/paper"
        corpus = SourceCorpus()
        if held:
            corpus.hold(url, page, total=len(page))
        claim = Claim(id="C1", text="The effect was two degrees.", type="factual",
                      grounding_status="grounded",
                      grounding_sources=[{"url": url, "quote": quote,
                                          "similarity_score": similarity,
                                          "authority_adjustment": adjustment,
                                          "authority_reason": "a reason"}])
        run = PipelineRun(user_query=QUESTION)
        run.claims = [claim]
        source_scoring.score_grounding_sources(run, corpus=corpus)
        rows.append([claim.grounding_status, claim.grounding_sources])
    return _value(rows)


@pytest.fixture
def parts(fake_storage, tmp_path, monkeypatch):
    """Works out the parts of a default run as the code has them now."""
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    return lambda: {"score/claims": _scored_claims(), "score/sources": _scored_sources(),
                    "wording/skill catalog": _skill_catalog(), **_sent()}


WHAT_TO_DO = """
A default research run is not what the change ledger has. If that was not meant,
undo it. If it was, a change to a score, a pass, a prompt or the wording a model
sees ships only with a comparison, a sweep or a study behind it, or the owner's
exception (ROADMAP_v3 §115, ME4; docs/CONTRIBUTING.md says how):

  1. write docs/changes/<slug>.jsonl, its first line the prediction;
  2. python scripts/change_ledger.py ship <slug> --behind <what> --reason "<why>"

An exception is the owner's to give. Do not edit a recorded value by hand.

What moved:
"""


def test_a_default_run_is_what_was_recorded(parts):
    now = parts()
    out = os.environ.get(change_ledger.PARTS_OUT)
    if out:
        with open(out, "w", encoding="utf-8") as handle:
            json.dump(now, handle)
    moved = change_ledger.moved(now, change_ledger.read_shipped(), change_ledger.read_all())
    assert not moved, WHAT_TO_DO + "\n".join(
        f"  {name}: {then or 'not in a run'} -> {value or 'not in a run'}"
        for name, (then, value) in moved.items())


# ---------------------------------------------------------------------------
# What moves a part, and what does not
# ---------------------------------------------------------------------------

@pytest.fixture
def moved(parts):
    """What has moved since the test began, so that a test of the check says
    nothing about whether the repository's own record is up to date."""
    before = parts()

    def since() -> set:
        now = parts()
        return {name for name in set(before) | set(now) if before.get(name) != now.get(name)}
    return since


def test_the_same_code_sends_the_same_run_twice(moved):
    assert moved() == set()


@pytest.mark.parametrize("pass_id", PASS_ORDER)
def test_a_reworded_prompt_moves_that_prompt_and_nothing_else(moved, monkeypatch, pass_id):
    monkeypatch.setitem(system_prompts.passes_prompts, pass_id,
                        system_prompts.passes_prompts[pass_id].replace("the", "The", 1))
    assert moved() == {f"prompt/{pass_id}"}


@pytest.mark.parametrize("name", ["citations", "read_source"])
def test_a_reworded_tool_moves_that_tool(moved, monkeypatch, name):
    """One a run is offered, and one it is offered only with supplied files."""
    schema = registry._tools[name].schema
    monkeypatch.setitem(schema, "description", schema["description"] + " Use it well.")
    assert moved() == {f"wording/{name}"}


def test_a_tool_taken_from_a_run_moves_what_is_offered(moved, monkeypatch):
    monkeypatch.delitem(registry._tools, "citations")
    assert moved() == {"wording/citations", "pass/tools offered"}


@pytest.mark.parametrize("constant,name", [
    ("ASSUMPTION_FLAG_PENALTY", "assumption_flag_penalty"),
    ("CRITIC_WEIGHT_FACTOR", "critic_weight_factor")])
def test_a_scoring_constant_moves_the_scores(moved, monkeypatch, constant, name):
    # The formula's own and the setting that ships at it: config.yaml holds
    # these since ROADMAP_v4 §177, and a test holds the two equal.
    monkeypatch.setattr(confidence_scoring, constant, 0.3)
    monkeypatch.setitem(config_schema.current().__dict__,
                        f"confidence_{name}", 0.3)
    found = moved()
    assert {"score/claims", f"score/confidence.{name}"} <= found
    assert not any(part.startswith(("prompt/", "wording/")) for part in found)


def test_a_scoring_rule_moves_the_scores_with_every_constant_as_it_was(moved, monkeypatch):
    real = confidence_scoring.source_quality
    monkeypatch.setattr(confidence_scoring, "source_quality",
                        lambda *a, **k: (real(*a, **k) or 0) / 2)
    found = moved()
    assert "score/claims" in found and not any("confidence." in part for part in found)


def test_how_a_source_is_scored_moves_the_scores(moved, monkeypatch):
    real = source_scoring.classify_domain
    monkeypatch.setattr(source_scoring, "classify_domain", lambda url, overrides=None: (
        real(url, overrides)[0], 0.5))
    assert "score/sources" in moved()


def test_what_goes_to_revision_moves_the_order_of_the_passes(moved, monkeypatch):
    monkeypatch.setattr(orchestrator, "FLAGGED_TIERS", frozenset({"UNVERIFIED", "LOW", "MEDIUM"}))
    assert "pass/Pass 6a input" in moved()


@pytest.mark.parametrize("function", ["_parse_corrective", "_shape_corrective"])
def test_the_words_of_a_correction_move_every_pass_that_can_be_sent_one(
        moved, monkeypatch, function):
    real = getattr(json_retry, function)
    monkeypatch.setattr(json_retry, function, lambda *args: real(*args) + " Please.")
    assert moved() == {f"pass/{pass_id} input" for pass_id in JSON_PASSES}


@pytest.mark.parametrize("name,part", [
    ("MAX_ITERATIONS", "pass/limits.max_iterations"),
    ("RESEARCH_CLAIMS_PER_CALL", "pass/limits.research_claims_per_call")])
def test_a_ceiling_a_pass_works_under_is_a_part(moved, monkeypatch, name, part):
    monkeypatch.setattr(config, name, getattr(config, name) + 1)
    assert moved() == {part}


@pytest.mark.parametrize("setting", list(system_prompts.SETTING_FILES))
def test_turning_a_setting_on_for_everyone_is_seen(moved, monkeypatch, setting):
    """Each ships off and waits on a study (§115's first use)."""
    assert getattr(config, setting.upper()) is False
    monkeypatch.setattr(config, setting.upper(), True)
    assert f"pass/{setting}" in moved()


def test_a_setting_that_ships_off_can_be_reworded(moved, monkeypatch):
    """Its words are in no default run. A study records the words it tried."""
    for setting, words in system_prompts.SETTING_PROMPTS.items():
        for pass_id in words:
            monkeypatch.setitem(words, pass_id, "Other words.")
    assert moved() == set()


def test_how_the_text_is_put_together_is_not_a_part(moved, monkeypatch):
    """What a refactor changes: the same words by another route, and tools
    registered in another order."""
    real = system_prompts.pass_prompt
    monkeypatch.setattr(system_prompts, "pass_prompt", lambda pass_id, *a, **k: "".join(
        line for line in real(pass_id, *a, **k).splitlines(keepends=True)))
    schema = registry._tools["citations"].schema
    monkeypatch.setattr(registry._tools["citations"], "schema",
                        dict(reversed(list(schema.items()))))
    monkeypatch.setattr(registry, "_tools", dict(reversed(list(registry._tools.items()))))
    assert moved() == set()


def test_every_setting_a_run_records_is_a_part_or_is_said_not_to_be(parts):
    """A name left in NOT_A_PART after its setting has gone would excuse the
    next one to take it."""
    found = parts()
    from core.reasoning import run_settings
    known = {f"limits.{name.lower()}" for name in run_settings._LIMITS}
    known |= {f"source_policy.{name.lower()}" for name in run_settings._SOURCE_POLICY}
    assert NOT_A_PART <= known, NOT_A_PART - known
    listed = {name.partition("/")[2] for name in found}
    assert known - NOT_A_PART <= listed, known - NOT_A_PART - listed


def test_every_part_is_named_by_what_the_ledger_covers(parts):
    found = parts()
    assert {name.partition("/")[0] for name in found} == set(change_ledger.ALTERS)
    assert all(isinstance(value, str) and value for value in found.values())


def test_the_command_that_records_a_change_works_out_the_same_run(parts):
    """`ship` runs the check in a process of its own, outside this one's
    fixtures, and records what that says."""
    assert change_ledger.default_run_parts() == parts()
