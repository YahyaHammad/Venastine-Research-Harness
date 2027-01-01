"""
tests/test_privacy_recipients.py

ROADMAP_v3 §136 (RT3, RT4), batch 313. Found by an outside review and
verified: PRIVACY.md said of the prompt and tool results "No other party sees
them from this harness", while `/critic`, `/submodel`, an ensemble roster and
the `classified` shell mode's decision model each send research content to a
provider of the user's choosing, and a router forwards what it receives to
whichever company serves the model. Its publishing advice named only
`report.md`, while a run folder keeps whole fetched pages in `sources/` and
the user's own files in `supplied/`.

These hold the disclosure to the code, the way test_dependency_notices.py
holds the notices to the manifests: a model role added to
`core/pipeline_models.ROLES` with no line in PRIVACY.md fails here.
"""

from __future__ import annotations

import pathlib
import re

from core import pipeline_models
from core.commands import CATALOG

ROOT = pathlib.Path(__file__).resolve().parents[1]

# Which command chooses each model role.
ROLE_COMMANDS = {"critic": "critic", "embedder": "embedder",
                 "subagent": "submodel", "fallback": "fallback"}


def _section(path: pathlib.Path, heading: str) -> str:
    text = path.read_text(encoding="utf-8")
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## )", text,
                      re.M | re.S)
    assert match, f"{path.name} has no '## {heading}' section"
    return match.group(1)


def _leaves() -> str:
    return _section(ROOT / "docs" / "PRIVACY.md", "What leaves your machine")


def test_every_model_role_is_mapped_to_its_command():
    assert set(ROLE_COMMANDS) == set(pipeline_models.ROLES)
    assert set(ROLE_COMMANDS.values()) <= set(CATALOG)


def test_every_model_role_says_what_it_receives():
    leaves = _leaves()
    for role, command in ROLE_COMMANDS.items():
        assert f"/{command}" in leaves, (
            f"PRIVACY.md's 'What leaves your machine' does not name "
            f"/{command}, which chooses the {role} model")


def test_the_other_ways_content_reaches_another_model_are_named():
    leaves = _leaves()
    assert "ensemble_models" in leaves
    assert "shell_classifier_" in leaves and "classified" in leaves
    assert "Passes 3a, 3b and 6b" in leaves


def test_the_critic_passes_named_are_the_ones_the_critic_runs():
    """The passes the disclosure names are read off the orchestrator: each
    one called with the critic's pair, and no other."""
    source = (ROOT / "core" / "reasoning" / "orchestrator.py").read_text(
        encoding="utf-8")
    routed = set(re.findall(
        r'_run_pass_with_json_retry\("(Pass \w+)", [^,]+, critic_model, '
        r'critic_provider', source))
    # Since batch 350 a pass that answers for claims is called through
    # `batched` (ROADMAP_v3 §104, OC2), with the pair as keywords.
    routed |= set(re.findall(
        r'\bbatched\(\s*"(Pass \w+)",[^)]*?model=critic_model,\s*'
        r'provider_name=critic_provider', source))
    assert routed == {"Pass 3a", "Pass 3b", "Pass 6b"}


def test_routers_are_said_to_pass_requests_on():
    leaves = _leaves()
    assert "OpenRouter" in leaves and "Inference Providers" in leaves
    assert "forwards" in leaves


def test_no_sentence_says_nobody_else_sees_the_prompt():
    assert "No other party sees" not in (ROOT / "docs" / "PRIVACY.md"
                                         ).read_text(encoding="utf-8")


def test_publishing_advice_covers_the_whole_run_folder():
    publish = _section(ROOT / "docs" / "PRIVACY.md", "If you publish a run")
    for name in ("report.md", "sources/", "supplied/",
                 "persist_source_text: false", "redistribution"):
        assert name in publish, name
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    paragraph = readme[readme.index("**Source use and publishing:**"):]
    paragraph = paragraph[:paragraph.index("\n")]
    for name in ("sources/", "supplied/", "respect_robots_txt: false",
                 "persist_source_text: false"):
        assert name in paragraph, name


def test_the_privacy_links_inside_the_file_resolve():
    text = (ROOT / "docs" / "PRIVACY.md").read_text(encoding="utf-8")
    anchors = {re.sub(r"[^\w\- ]", "", h.strip().lower()).replace(" ", "-")
               for h in re.findall(r"^#+ (.*)$", text, re.M)}
    for target in re.findall(r"\]\(#([^)]+)\)", text):
        assert target in anchors, target
