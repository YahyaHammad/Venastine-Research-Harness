"""ROADMAP_v4 §170: a worked example and a checklist for each JSON pass.

The decisions (EP1-EP5) are the owner's, so each has a test that a reversal
of it would fail: every JSON pass has its own file, a model gets it only when
its profile says "elaborated", the critic's passes follow the critic's own
profile, each example is a payload the pass's own validator accepts, and the
examples are made up -- example.org only, no tool calls a model could copy.
"""

import json
import os
import re

import pytest

from core import model_profiles
from core.reasoning import payload_validation
from prompts import system_prompts

MAIN = ("ANTHROPIC", "claude-sonnet-5")
CRITIC = ("DEEPSEEK", "deepseek-chat")

#: The passes whose reply is parsed as JSON: payload_validation.SPECS,
#: which refuses a pass it has no spec for (§30, B11).
JSON_PASSES = sorted(payload_validation.SPECS)


def _example(pass_id: str) -> str:
    with open(system_prompts.elaborated_file(pass_id), encoding="utf-8") as f:
        return f.read()


def _json_blocks(text: str) -> list:
    return [json.loads(block) for block in
            re.findall(r"```json\n(.*?)\n```", text, flags=re.DOTALL)]


def _elaborate(pair) -> None:
    saved, message = model_profiles.set_value(*pair, "pass_prompts",
                                              "elaborated")
    assert saved, message


class TestEveryJsonPassHasOne:
    """EP1: one file per JSON pass, and none for a pass that is not one."""

    def test_the_json_passes_are_the_ones_the_validator_knows(self):
        assert JSON_PASSES == sorted(["Pass 0", "Pass 2", "Pass 3a",
                                      "Pass 3b", "Pass 3c", "Pass 4",
                                      "Pass 5b", "Pass 6a", "Pass 6b"])

    @pytest.mark.parametrize("pass_id", JSON_PASSES)
    def test_each_json_pass_has_a_file(self, pass_id):
        assert os.path.isfile(system_prompts.elaborated_file(pass_id))

    def test_there_is_no_file_for_anything_else(self):
        names = sorted(os.listdir(system_prompts.ELABORATED_DIR))
        assert names == sorted(
            os.path.basename(system_prompts.elaborated_file(p))
            for p in JSON_PASSES)

    @pytest.mark.parametrize("pass_id", JSON_PASSES)
    def test_each_file_has_one_example_and_a_checklist(self, pass_id):
        text = _example(pass_id)
        assert text.startswith("## A worked example (made up)\n")
        assert text.count("## Checklist") == 1
        assert len(_json_blocks(text)) == 1
        checklist = text.split("## Checklist", 1)[1]
        assert len(re.findall(r"^- ", checklist, flags=re.MULTILINE)) >= 3


class TestTheExamplesAreValidAnswers:
    """EP4: each "good answer" is what its pass's validator accepts."""

    @pytest.mark.parametrize("pass_id", JSON_PASSES)
    def test_the_example_passes_its_own_validator(self, pass_id):
        (payload,) = _json_blocks(_example(pass_id))
        payload_validation.validate(pass_id, payload)

    @pytest.mark.parametrize("pass_id", ["Pass 3a", "Pass 3b", "Pass 5b"])
    def test_claim_ids_resolve_against_the_example_claims(self, pass_id):
        (claims,) = _json_blocks(_example("Pass 2"))
        (payload,) = _json_blocks(_example(pass_id))
        payload_validation.validate(pass_id, payload,
                                    claim_ids={c["id"] for c in claims})

    def test_the_claims_depend_only_on_each_other(self):
        (claims,) = _json_blocks(_example("Pass 2"))
        ids = [c["id"] for c in claims]
        assert len(ids) == len(set(ids))
        for claim in claims:
            assert set(claim["depends_on"]) <= set(ids) - {claim["id"]}


class TestTheExamplesAreMadeUp:
    """EP5: invented, labelled, and nothing a model could act on."""

    @pytest.mark.parametrize("pass_id", JSON_PASSES)
    def test_it_says_it_is_made_up_and_not_to_be_cited(self, pass_id):
        text = _example(pass_id)
        assert "Harrowmere is a made-up town" in text
        assert "never cite it" in text
        assert "the rules above win" in text

    @pytest.mark.parametrize("pass_id", JSON_PASSES)
    def test_every_link_is_example_org(self, pass_id):
        urls = re.findall(r"https?://[^\s\"')\]]+", _example(pass_id))
        assert all(re.match(r"https://example\.org/", url) for url in urls)

    @pytest.mark.parametrize("pass_id", JSON_PASSES)
    def test_there_is_no_tool_call_to_copy(self, pass_id):
        text = _example(pass_id).lower()
        for shape in ("tool_use", "tool_call", "function_call", "<invoke",
                      "\"name\": \"web_search", "\"arguments\"", "<tool"):
            assert shape not in text, shape


class TestOnlyWhenTheProfileSaysSo:
    """EP2: short is the shipped prompt; elaborated is a profile setting."""

    def test_the_default_is_short(self):
        assert model_profiles.value(*MAIN, "pass_prompts") == "short"

    def test_the_setting_takes_only_its_two_values(self):
        saved, message = model_profiles.set_value(*MAIN, "pass_prompts",
                                                  "verbose")
        assert not saved
        assert "short or elaborated" in message
        assert model_profiles.profile_for(*MAIN) == {}

    def test_a_hand_edited_value_outside_the_two_is_ignored(self):
        path = model_profiles.store_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"version": model_profiles.STORE_VERSION, "profiles": {
                "|".join(MAIN): {"pass_prompts": "verbose"}}}, handle)
        assert model_profiles.value(*MAIN, "pass_prompts") == "short"
        assert "## A worked example" not in system_prompts.pass_prompt(
            "Pass 2", provider_name=MAIN[0], model=MAIN[1])

    @pytest.mark.parametrize("pass_id", JSON_PASSES)
    def test_short_sends_the_prompt_unchanged(self, pass_id):
        assert system_prompts.pass_prompt(pass_id, provider_name=MAIN[0],
                                          model=MAIN[1]) \
            == system_prompts.pass_prompt(pass_id)

    @pytest.mark.parametrize("pass_id", JSON_PASSES)
    def test_elaborated_adds_that_pass_example_and_no_other(self, pass_id):
        _elaborate(MAIN)
        prompt = system_prompts.pass_prompt(pass_id, provider_name=MAIN[0],
                                            model=MAIN[1])
        own = _example(pass_id).strip()
        assert own in prompt
        for other in JSON_PASSES:
            if other != pass_id:
                assert _example(other).strip() not in prompt
        assert prompt.index(own) > prompt.index(
            system_prompts.passes_prompts[pass_id][-200:])

    def test_a_pass_without_a_file_is_unchanged(self):
        _elaborate(MAIN)
        assert system_prompts.pass_prompt(
            "Pass 1", provider_name=MAIN[0], model=MAIN[1]) \
            == system_prompts.pass_prompt("Pass 1")

    def test_with_no_model_named_nothing_is_added(self):
        _elaborate(MAIN)
        assert "## A worked example" not in system_prompts.pass_prompt(
            "Pass 2")

    def test_the_example_goes_before_the_catalogs(self):
        _elaborate(MAIN)
        plain = system_prompts.pass_prompt("Pass 2")
        prompt = system_prompts.pass_prompt("Pass 2", provider_name=MAIN[0],
                                            model=MAIN[1])
        tail = plain[len(system_prompts._with_falsification(
            "Pass 2", system_prompts.passes_prompts["Pass 2"])):]
        assert prompt.endswith(tail)


class TestTheCriticFollowsItsOwnProfile:
    """EP3: a pass is shaped for the model that runs it."""

    def test_the_main_model_elaborated_leaves_the_critic_short(self):
        _elaborate(MAIN)
        assert "## A worked example" not in system_prompts.pass_prompt(
            "Pass 3b", provider_name=CRITIC[0], model=CRITIC[1])

    def test_the_critic_elaborated_leaves_the_main_model_short(self):
        _elaborate(CRITIC)
        assert "## A worked example" in system_prompts.pass_prompt(
            "Pass 3b", provider_name=CRITIC[0], model=CRITIC[1])
        assert "## A worked example" not in system_prompts.pass_prompt(
            "Pass 2", provider_name=MAIN[0], model=MAIN[1])

    @pytest.mark.parametrize("pair,shown", [(MAIN, False), (CRITIC, True)])
    def test_the_loop_asks_for_the_running_model_prompt(
            self, mocker, fake_storage, pair, shown):
        """Through the real entry point the orchestrator uses for every
        pass, the critic's included (§11 routes 3a/3b/6b to the critic's
        pair): the system prompt the model is sent is shaped by the pair
        that runs the pass."""
        from core.loop import RunAgentLoop
        from tests.conftest import drain, make_model_response, make_stream_sequence

        _elaborate(CRITIC)
        mocker.patch("core.loop.api_initialization", return_value=object())
        stream = mocker.patch(
            "core.loop.call_model_stream",
            side_effect=make_stream_sequence(make_model_response(text="[]")))
        spy = mocker.spy(system_prompts, "pass_prompt")
        drain(RunAgentLoop.stream_deep_research_mode(
            pass_input="q", model=pair[1], pass_id="Pass 3b",
            provider_name=pair[0], max_total_tokens=None))
        assert spy.call_args.kwargs["provider_name"] == pair[0]
        assert spy.call_args.kwargs["model"] == pair[1]
        assert ("## A worked example" in spy.spy_return) is shown
        assert stream.called
