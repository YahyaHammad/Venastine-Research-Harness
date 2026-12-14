"""
tools/builtin/load_skill.py

Skill progressive disclosure (ROADMAP_v2 §14): the model's system prompt
lists available skills as name + one-line description only; this tool
returns a skill's full body on request. View-only -- activation
semantics (additional_tools, slash commands) belong to §19's
SkillManager, not here.
"""

from core import config_loader
from skills import usage

TOOL_SCHEMA = {
    "name": "load_skill",
    "description": "View the full instructions of an available skill. "
                   "The system prompt lists available skills by name and "
                   "one-line summary; call this with a skill name to load "
                   "its complete methodology before following it.",
    "input_schema": {
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": "Skill name exactly as listed in the "
                               "Available skills catalog.",
            },
        },
        "required": ["name"],
    },
}


def has_skills() -> bool:
    """ToolSpec.available_check (ROADMAP_v2 §15, review finding F5).

    With no skills discovered -- or before config_loader.initialize() has
    run at all -- the system prompt carries no catalog, so this tool's
    only possible answer is "Unknown skill". Advertising it anyway is the
    same defect shape as the fetch_url one §15 exists to fix: a schema the
    model can see, choose, and never get value from. Returning False here
    keeps it out of registry.schemas() until there is something to load.

    Reads the SAME function prompt assembly uses (skill_catalog_text, via
    prompts/system_prompts.with_skill_catalog) rather than a parallel
    check, so "advertised" and "catalogued" cannot drift apart.
    """
    return bool(config_loader.skill_catalog_text())


def run(params: dict, memory=None) -> dict:
    # params.get, not params[]. NO provider validates tool inputs against
    # the schema, so a call with the key missing or misspelled raised a
    # bare KeyError -- and _run() catches only ToolCallDenied, so it
    # aborted the whole turn, skipped any remaining batched tool calls,
    # and persisted no tool_result for the tool_use id. An error dict
    # lets the model see what it got wrong and correct itself, which is
    # what the unknown-name branch two lines down already does.
    #
    # THE ONE OF THESE WRITTEN IN THE PAST TENSE, and therefore the one
    # that stayed true: four siblings said the same thing in the PRESENT
    # tense, and dispatch() has contained a handler's exception since
    # well before they were written. The last two clauses are the
    # precise ones -- the parallel path converts a raise into THIS call's
    # error result so the siblings' finished work and the tool_use id's
    # reply both survive. tools/base.py carries the one copy of all of it
    # now, including the half none of these mentioned: a GATE's raise is
    # not contained (batch 146).
    name = params.get("name")
    if not name:
        return {"error": "load_skill requires a 'name' -- the skill's name "
                         "exactly as listed in the available skills catalog."}
    skill = config_loader.get_skill(name)
    if skill is None:
        return {"error": f"Unknown skill: {name!r} is not in "
                         f"the available skills catalog."}
    # ROADMAP_v4 §155 (SU1, SU6). A load the model made is a use. The
    # thread comes from the registry's `memory` injection -- the same route
    # `pin` takes -- not from a ContextVar: the loop is a generator, and a
    # value set around it would have to be reset from whatever context
    # resumed it last. `record` never raises for the disk (SU4), so the
    # body is returned whether or not the line was written.
    usage.record_use(skill, "model", getattr(memory, "thread_id", None))
    return {"result": skill.body}
