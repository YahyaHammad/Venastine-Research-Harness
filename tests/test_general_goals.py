"""
test_general_goals.py

ROADMAP_v4 §162. The shipped `general` agent has two sets of
instructions, picked in config.yaml:

  GG1  `general_agent_instructions` is "process" (agents/builtin/general.md,
       the default) or "goals" (agents/variants/general-goals.md), and
       only the instructions change: the tools, the step limit and the
       code limits on subagents come from general.md either way.
  GG2  only the harness `general` agent is affected.
  GG3  an unreadable variant file falls back to general.md's body with a
       warning, rather than failing the turn.
  GG4  the variant is a body only and sits outside agents/builtin/, so it
       never loads as an agent of its own.
"""
import dataclasses
import logging
import os

import pydantic
import pytest
import yaml

import config
import config_schema
from agents import manager as manager_module
from agents.manager import instructions_for, manager
from core import config_loader

GENERAL_MD = os.path.join(os.path.dirname(manager_module.__file__),
                          "builtin", "general.md")


@pytest.fixture
def roster(real_harness_tier):
    config_loader.initialize(str(real_harness_tier))
    return config_loader.get_agents()


def _goals():
    with open(manager_module.GENERAL_GOALS_PATH, encoding="utf-8") as f:
        return f.read().strip()


# ---- GG1: the setting -------------------------------------------------------

class TestTheSetting:
    def test_the_shipped_value_is_process(self):
        with open(os.path.join(os.path.dirname(config.__file__),
                               "config.yaml"), encoding="utf-8") as f:
            assert yaml.safe_load(f)["general_agent_instructions"] == "process"

    def test_only_the_two_names_are_accepted(self):
        field = config_schema.HarnessConfig.model_fields[
            "general_agent_instructions"]
        adapter = pydantic.TypeAdapter(field.annotation)
        for good in ("process", "goals"):
            assert adapter.validate_python(good) == good
        with pytest.raises(pydantic.ValidationError):
            adapter.validate_python("goal")


# ---- GG1: which body runs ---------------------------------------------------

class TestWhichBodyRuns:
    def test_process_runs_general_md(self, roster, monkeypatch):
        monkeypatch.setattr(config, "GENERAL_AGENT_INSTRUCTIONS", "process",
                            raising=False)
        general = roster["general"]
        assert instructions_for(general) == general.body

    def test_goals_runs_the_variant(self, roster, monkeypatch):
        monkeypatch.setattr(config, "GENERAL_AGENT_INSTRUCTIONS", "goals",
                            raising=False)
        assert instructions_for(roster["general"]) == _goals()

    def test_the_prompt_carries_one_body_or_the_other(self, roster,
                                                      monkeypatch):
        # No memories: this is about the body, and memories read storage.
        general = dataclasses.replace(roster["general"], use_memory=False)
        monkeypatch.setattr(config, "GENERAL_AGENT_INSTRUCTIONS", "goals",
                            raising=False)
        goals_prompt = manager.system_prompt_for(general, "base")
        monkeypatch.setattr(config, "GENERAL_AGENT_INSTRUCTIONS", "process",
                            raising=False)
        process_prompt = manager.system_prompt_for(general, "base")

        assert _goals() in goals_prompt
        assert general.body not in goals_prompt
        assert general.body in process_prompt
        assert _goals() not in process_prompt
        assert "## Agent: general" in goals_prompt

    def test_only_the_instructions_change(self, roster, monkeypatch):
        """The tools and the step limit come from general.md's frontmatter
        under either setting, so a comparison measures the wording."""
        monkeypatch.setattr(config, "GENERAL_AGENT_INSTRUCTIONS", "goals",
                            raising=False)
        general = config_loader.get_agent("general")
        assert general == roster["general"]
        assert "spawn_subagent" in general.allowed_tools
        assert general.max_steps == 20

    def test_an_unset_attribute_reads_as_process(self, roster, monkeypatch):
        monkeypatch.delattr(config, "GENERAL_AGENT_INSTRUCTIONS",
                            raising=False)
        general = roster["general"]
        assert instructions_for(general) == general.body


# ---- GG2: the harness general agent only ------------------------------------

class TestOnlyTheHarnessGeneral:
    @pytest.fixture(autouse=True)
    def _goals_on(self, monkeypatch):
        monkeypatch.setattr(config, "GENERAL_AGENT_INSTRUCTIONS", "goals",
                            raising=False)

    @pytest.mark.parametrize("name", ("plan", "build", "explore", "writer"))
    def test_other_shipped_agents_keep_their_bodies(self, roster, name):
        agent = roster[name]
        assert instructions_for(agent) == agent.body

    @pytest.mark.parametrize("tier", ("user", "project"))
    def test_a_general_from_another_tier_keeps_its_body(self, roster, tier):
        other = dataclasses.replace(roster["general"], tier=tier,
                                    body="my own general")
        assert instructions_for(other) == "my own general"


# ---- GG3: a missing file ----------------------------------------------------

class TestAMissingFile:
    def test_falls_back_to_general_md_with_a_warning(self, roster,
                                                     monkeypatch, tmp_path,
                                                     caplog):
        monkeypatch.setattr(config, "GENERAL_AGENT_INSTRUCTIONS", "goals",
                            raising=False)
        monkeypatch.setattr(manager_module, "GENERAL_GOALS_PATH",
                            str(tmp_path / "gone.md"))
        general = roster["general"]
        with caplog.at_level(logging.WARNING, logger="agents.manager"):
            assert instructions_for(general) == general.body
        assert "general_agent_instructions is goals" in caplog.text


# ---- GG4: the file itself ---------------------------------------------------

class TestTheVariantFile:
    def test_it_is_a_body_with_no_frontmatter(self):
        assert not _goals().startswith("---")

    def test_it_is_not_discovered_as_an_agent(self, roster):
        assert os.path.dirname(manager_module.GENERAL_GOALS_PATH) != \
            os.path.dirname(GENERAL_MD)
        paths = {agent.path for agent in roster.values()}
        assert manager_module.GENERAL_GOALS_PATH not in paths

    def test_it_names_every_leaf_general_can_spawn(self, roster):
        """The variant is what the model reads about who to hand work to,
        so a leaf it leaves out is one the model is not told of."""
        text = _goals()
        leaves = [name for name, agent in roster.items()
                  if agent.spawnable and name != "general"]
        assert leaves
        for leaf in leaves:
            assert f"`{leaf}`" in text, leaf

    def test_it_leaves_the_code_limits_to_the_code(self):
        """GG1: the caps on subagents running at once and on nesting stay
        code limits, and the goal-based text does not restate them."""
        text = _goals().lower()
        assert "three at once" not in text
        assert "depth" not in text

    def test_it_is_shorter_than_general_md(self, roster):
        assert len(_goals()) < len(roster["general"].body)
