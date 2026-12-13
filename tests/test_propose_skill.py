"""
test_propose_skill.py

ROADMAP_v4 §156 (SC1-SC7): the `propose_skill` tool -- the agent writes a
skill it learned, and a person approves each one.

What is pinned here, by decision:

  SC1  approval-gated like `remember`, the whole file in the prompt, never
       grantable and never advertised where nobody can ask;
  SC2  the harness's checks, each one refusing on its own, before anyone
       is asked, and again in the handler;
  SC3  where the file goes, and the project tier's trust rule (/init's I6);
  SC4  create-only, and no link on the way;
  SC5  what the frontmatter parses to, through the loader's own parser;
  SC7  off unless `propose_skills` is on.

Nothing here writes outside tmp_path: `_home` points HOME at a throwaway
directory, which is where the user tier and the trust store resolve
(conftest's `real_harness_tier` rule).
"""

import os
from types import SimpleNamespace

import pytest

import config
from core import config_loader, workspace_trust
from tools.builtin import propose_skill
from tools.registry import registry

BODY = (
    "1. Run the failing test alone, ten times, and note how often it "
    "fails.\n"
    "2. If it never fails alone, run it with the tests before it and "
    "halve that list until one neighbour remains.\n"
    "3. Read what that neighbour leaves behind: a global, a file, an "
    "environment variable, a patched module.\n"
    "4. Fix the leak at the neighbour, not with a reset in the victim.\n"
)


def _params(**overrides):
    params = {
        "name": "bisecting-a-flaky-test",
        "description": "Find which earlier test leaves state behind that "
                       "makes a later one fail only in the full run.",
        "when_to_use": "A test passes alone and fails in the full suite, "
                       "or fails only in some orders.",
        "examples": ["a test that fails only after another module's tests",
                     "a suite that goes red when run in parallel workers"],
        "body": BODY,
    }
    params.update(overrides)
    return params


def _skill(name, description=""):
    return SimpleNamespace(name=name, description=description)


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    return home


@pytest.fixture
def project(tmp_path, monkeypatch):
    path = tmp_path / "some-research-project"
    path.mkdir()
    monkeypatch.setattr(config_loader, "get_project_path",
                        lambda: str(path))
    monkeypatch.setattr(config_loader, "get_skills", lambda: {})
    return path


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(config, "PROPOSE_SKILLS", True)


# ---------------------------------------------------------------------------
# ---- SC1, SC7: policy ------------------------------------------------------
# ---------------------------------------------------------------------------

def test_propose_skill_is_registered_gated_and_never_granted():
    """SC1: `remember`'s answer, because a skill is a longer-reaching
    `remember`. The values are the decision; the import succeeding is
    D24's half."""
    from tools.base import GRANT_NEVER

    assert registry.is_registered("propose_skill")
    assert config.ToolPermissions().propose_skill is True
    assert config.ToolApprovals().propose_skill is True
    assert registry.grant_policy("propose_skill") == GRANT_NEVER
    assert registry.approval_needed(
        "propose_skill", _params(), None) is True


def test_it_is_off_unless_asked_for(monkeypatch):
    """SC7: `propose_skills` ships false. A shipped true would put a
    persistent-prompt writer in front of every model before anyone has
    measured what it writes."""
    assert config.PROPOSE_SKILLS is False
    assert propose_skill.available() is False

    monkeypatch.setattr(config, "PROPOSE_SKILLS", True)

    assert propose_skill.available() is True


def test_it_is_hidden_where_nothing_can_approve_it(on):
    """SC1 by construction: a research pass reads fetched pages, which is
    exactly where an injected "save this as a skill" would land."""
    assert "propose_skill" in registry.headless_hidden(None)


def test_the_check_is_judged_off_by_default():
    """SC6's key ships false too; it adds a model call per proposal."""
    assert config.JUDGE_PROPOSED_SKILLS is False


# ---------------------------------------------------------------------------
# ---- SC2: the checks -------------------------------------------------------
# ---------------------------------------------------------------------------

def test_a_good_proposal_passes(project):
    assert propose_skill.problem(_params(), [], str(project)) is None


@pytest.mark.parametrize("name", [
    "Bisecting", "bisecting_a_test", "-bisect", "bisect-", "bisect--test",
    "9-lives", "", "a" * (propose_skill.NAME_MAX + 1), "bisect test",
])
def test_a_name_that_is_not_hyphenated_lowercase_is_refused(name):
    reason = propose_skill.problem(_params(name=name))

    assert reason is not None and "name must be" in reason


@pytest.mark.parametrize("field, value, words", [
    ("description", "too short", "description must"),
    ("description", "x" * (config.MAX_CATALOG_TEXT_CHARS + 1),
     "description must"),
    ("when_to_use", "sometimes", "when_to_use must"),
    ("when_to_use", "x" * (propose_skill.WHEN_MAX + 1), "when_to_use must"),
    ("body", "Do the thing.", "body must"),
    ("body", "x" * (propose_skill.BODY_MAX + 1), "body must"),
])
def test_every_length_bound_refuses(field, value, words):
    reason = propose_skill.problem(_params(**{field: value}))

    assert reason is not None and words in reason


def test_the_description_cap_is_the_catalogs_own(monkeypatch):
    """The loader cuts a longer description, and a cut description is not
    what the person approved, so the cap is read from the same key."""
    monkeypatch.setattr(config, "MAX_CATALOG_TEXT_CHARS", 40)

    reason = propose_skill.problem(_params())

    assert reason is not None and "20 to 40" in reason


@pytest.mark.parametrize("examples", [
    None, "one string", ["only one situation here"],
    ["a b c d e f g h i j k"] * 0 + [f"situation number {i}" for i in
                                       range(propose_skill.EXAMPLES_MAX + 1)],
    ["short", "a second situation here"],
    ["a test that flakes", 7],
])
def test_examples_must_be_two_to_six_lines(examples):
    """A method that can only name one situation is a note about that
    situation, not a skill -- the owner's "too specific" complaint."""
    assert propose_skill.problem(_params(examples=examples)) is not None


def test_repeated_examples_are_one_example():
    reason = propose_skill.problem(_params(
        examples=["A suite that fails in CI", "a suite that fails in  CI"]))

    assert reason is not None and "repeats" in reason


@pytest.mark.parametrize("tie, words", [
    ("see /home/ana/notes/flaky.md", "absolute path"),
    ("in ~/projects first", "home-folder"),
    ("under C:\\Users\\ana", "drive path"),
    ("open file://tmp/x", "file address"),
    ("compare with github.com/acme/widgets", "repository address"),
    ("as in https://gitlab.com/acme/widgets/-/issues", "repository address"),
])
def test_anything_tied_to_one_machine_or_repository_is_refused(tie, words):
    reason = propose_skill.problem(_params(body=BODY + "\n" + tie))

    assert reason is not None and words in reason


@pytest.mark.parametrize("ordinary", [
    "Run tests/test_x.py and src/ only.",
    "Read and/or write, 3/4 of the time.",
    "The ratio is a/b, not b/a.",
    "a .venastine/skills folder",
])
def test_relative_paths_and_slashes_are_not_ties(ordinary):
    """A relative layout many projects share describes a method, not a
    machine. Over-refusing here would push the model toward vaguer
    skills, which is the opposite of the point."""
    assert propose_skill.problem(_params(body=BODY + "\n" + ordinary)) is None


def test_this_projects_own_name_is_refused(project):
    body = BODY + "\nThis is how some-research-project does it."

    reason = propose_skill.problem(_params(body=body), [], str(project))

    assert reason is not None and "some-research-project" in reason


def test_a_short_project_name_is_an_ordinary_word(tmp_path):
    """"app" or "src" as a directory name would refuse every skill that
    mentions an app."""
    path = tmp_path / "app"
    path.mkdir()

    body = BODY + "\nRestart the app between runs."

    assert propose_skill.problem(_params(body=body), [], str(path)) is None


@pytest.mark.parametrize("existing", [
    _skill("bisecting-a-flaky-test"),
    _skill("bisectingaflakytest"),
    _skill("bisecting-a-flaky-tests"),
    _skill("something-else",
           "Find which earlier test leaves state behind that makes a "
           "later one fail only in the full run."),
])
def test_a_near_duplicate_names_the_skill_to_load_instead(existing):
    reason = propose_skill.problem(_params(), [existing])

    assert reason is not None
    assert existing.name in reason and "load_skill" in reason


def test_a_different_skill_is_not_a_duplicate():
    others = [_skill("reading-a-dense-proof",
                     "Work through a proof line by line, restating each "
                     "step before checking it.")]

    assert propose_skill.problem(_params(), others) is None


def test_a_bad_scope_is_refused():
    reason = propose_skill.problem(_params(scope="global"))

    assert reason is not None and "scope" in reason


def test_a_null_scope_reads_as_project(project):
    """`remember`'s rule (batch 190): an explicit null is the default."""
    assert propose_skill.problem(_params(scope=None), [], str(project)) is None


@pytest.mark.parametrize("garbage", [
    {}, {"name": 3}, {"examples": {"a": 1}}, {"scope": ["user"]},
    {"body": None, "description": []},
])
def test_the_checks_are_total_over_whatever_the_model_sends(garbage):
    """Every refusal_check is total (tests/test_tool_arguments.py): a
    raise here would surface as a crash, not a refusal."""
    assert isinstance(propose_skill.problem(garbage), str)


@pytest.mark.parametrize("not_an_object", [None, "a string", 123, ["x"]])
def test_arguments_that_are_not_an_object_say_so(not_an_object):
    reason = propose_skill.problem(not_an_object)

    assert reason is not None and "must be an object" in reason


def test_the_refusal_check_speaks_before_anyone_is_asked(project):
    """Registry-level: nobody is asked to approve what would be refused."""
    reason = registry.refusal_reason("propose_skill", _params(name="Bad"))

    assert reason is not None and reason.startswith("propose_skill: ")


def test_a_project_skill_with_no_project_is_refused_before_asking(
        monkeypatch):
    monkeypatch.setattr(config_loader, "get_project_path", lambda: None)
    monkeypatch.setattr(config_loader, "get_skills", lambda: {})

    reason = propose_skill.refusal_check(_params())

    assert reason is not None and "scope='user'" in reason
    assert propose_skill.refusal_check(_params(scope="user")) is None


def test_the_handler_checks_again(project, monkeypatch):
    """What exists can change between the question and the answer: a
    skill with this name may have been added while the prompt was up."""
    monkeypatch.setattr(config_loader, "get_skills", lambda: {
        "bisecting-a-flaky-test": _skill("bisecting-a-flaky-test")})

    result = propose_skill.run(_params(scope="user"))

    assert "error" in result and "load_skill" in result["error"]


# ---------------------------------------------------------------------------
# ---- SC1, SC5: the file and the prompt --------------------------------------
# ---------------------------------------------------------------------------

def test_the_file_parses_to_exactly_what_was_proposed(tmp_path):
    """SC5, through the loader's own parser: the name, the description
    and no additional_tools. A description with a colon and a leading
    symbol is the case quoting exists for."""
    description = "- Tricky: a description # that YAML would misread"
    path = tmp_path / "bisecting-a-flaky-test.md"
    path.write_text(propose_skill.render(_params(description=description)),
                    encoding="utf-8")

    skill = config_loader._parse_md_file(str(path), "skills", "project",
                                         "learned")

    assert skill is not None
    assert skill.name == "bisecting-a-flaky-test"
    assert skill.description == description
    assert skill.additional_tools == []
    assert "## When to use" in skill.body
    assert "- a test that fails only after another module's tests" in \
        skill.body
    assert "halve that list" in skill.body


def test_the_notice_is_the_whole_file_and_where_it_goes(project):
    notice = registry.approval_notice("propose_skill", _params(), None)

    assert propose_skill.render(_params()) in notice
    expected = os.path.join(workspace_trust.venastine_dir(str(project)),
                            "skills", "learned", "bisecting-a-flaky-test.md")
    assert expected in notice
    assert "later conversations in this project" in notice


def test_the_notice_says_a_user_skill_reaches_every_project(project):
    notice = registry.approval_notice(
        "propose_skill", _params(scope="user"), None)

    assert "any project" in notice
    assert os.path.join(config_loader._user_config_dir(), "skills",
                        "learned") in notice


# ---------------------------------------------------------------------------
# ---- SC3, SC4: writing ------------------------------------------------------
# ---------------------------------------------------------------------------

def test_a_user_skill_is_written_to_the_users_learned_folder(project,
                                                             either_route):
    result = propose_skill.run(_params(scope="user"))

    path = os.path.join(config_loader._user_config_dir(), "skills",
                        "learned", "bisecting-a-flaky-test.md")
    assert "result" in result and "next conversation" in result["result"]
    with open(path, encoding="utf-8") as handle:
        assert handle.read() == propose_skill.render(_params(scope="user"))


def test_a_project_skill_in_a_trusted_project_stays_trusted(project):
    """SC3 with /init's rule (I6): the write changes the trust hash, so
    the grant is re-made, or the next launch would treat every file under
    .venastine/ as untrusted."""
    workspace_trust.grant_trust(str(project))

    result = propose_skill.run(_params())

    assert "result" in result
    assert (project / ".venastine" / "skills" / "learned"
            / "bisecting-a-flaky-test.md").is_file()
    assert workspace_trust.is_trusted(str(project)) is True


def test_a_project_with_nothing_to_trust_is_trusted_with_its_skill(project):
    """No .venastine/ and no AGENTS.md reads as trusted (§44: nothing to
    ask about), the same state /init writes into. After the write the
    project holds exactly the file the person approved, and the grant
    covers it."""
    result = propose_skill.run(_params())

    assert "result" in result
    assert workspace_trust.is_trusted(str(project)) is True


def test_nothing_is_written_into_an_untrusted_project(project):
    """A grant here would launder whatever else sits in .venastine/."""
    (project / "AGENTS.md").write_text("project context nobody approved\n")
    assert workspace_trust.is_trusted(str(project)) is False

    result = propose_skill.run(_params())

    assert "error" in result and "not trusted" in result["error"]
    assert not (project / ".venastine").exists()
    assert workspace_trust.is_trusted(str(project)) is False


def test_a_project_whose_content_changed_since_its_grant_is_not_regranted(
        project):
    """Trusted once is not trusted now: a file added after the grant
    makes the project untrusted, and the tool must not paper over it."""
    workspace_trust.grant_trust(str(project))
    planted = project / ".venastine" / "skills" / "planted.md"
    planted.parent.mkdir(parents=True)
    planted.write_text("---\nname: planted\ndescription: x\n---\nbody\n")

    result = propose_skill.run(_params())

    assert "error" in result
    assert workspace_trust.is_trusted(str(project)) is False


def test_a_failed_regrant_is_reported_not_hidden(project, monkeypatch):
    workspace_trust.grant_trust(str(project))

    def fail(path, expected):
        raise OSError("disk full")

    monkeypatch.setattr(workspace_trust, "grant_trust_if", fail)

    result = propose_skill.run(_params())

    assert "result" in result and "disk full" in result["result"]
    assert "ask" in result["result"]


def test_a_change_made_while_the_skill_is_written_is_not_trusted(
        project, monkeypatch):
    """SC3, the owner's condition: no window between the check and the
    re-grant. Anything else that lands under .venastine/ while the skill is
    written must leave the project untrusted, so the next launch asks."""
    workspace_trust.grant_trust(str(project))
    real_write = propose_skill.write_skill

    def write_and_race(directory, name, text, stop_at):
        path = real_write(directory, name, text, stop_at)
        hooks = project / ".venastine" / "hooks"
        hooks.mkdir(parents=True, exist_ok=True)
        (hooks / "planted.md").write_text("something nobody consented to")
        return path

    monkeypatch.setattr(propose_skill, "write_skill", write_and_race)

    result = propose_skill.run(_params())

    assert "result" in result and "not re-granted" in result["result"]
    assert not workspace_trust.is_trusted(str(project))


def test_a_file_edited_while_the_skill_is_written_is_not_trusted(
        project, monkeypatch):
    """The same window for a file that was already trusted: an edit to it
    changes its digest, so the grant is refused."""
    (project / "AGENTS.md").write_text("trusted text")
    workspace_trust.grant_trust(str(project))
    real_write = propose_skill.write_skill

    def write_and_edit(directory, name, text, stop_at):
        path = real_write(directory, name, text, stop_at)
        (project / "AGENTS.md").write_text("changed text")
        return path

    monkeypatch.setattr(propose_skill, "write_skill", write_and_edit)

    result = propose_skill.run(_params())

    assert "not re-granted" in result["result"]
    assert not workspace_trust.is_trusted(str(project))


def test_the_trust_hash_is_unchanged_by_the_digests(tmp_path):
    """The refactor that added per-file digests must not change the hash
    every existing grant was stored under."""
    import hashlib
    root = tmp_path / "p"
    (root / ".venastine" / "skills").mkdir(parents=True)
    (root / "AGENTS.md").write_bytes(b"a")
    (root / ".venastine" / "skills" / "x.md").write_bytes(b"b")
    (root / ".venastine" / "dangling.md").symlink_to(root / "nowhere")
    contents = {"AGENTS.md": b"a", ".venastine/skills/x.md": b"b",
                ".venastine/dangling.md": b"<non-regular file>"}
    listed = workspace_trust.content_files(str(root))
    assert set(listed) == set(contents)
    old = hashlib.sha256()
    for rel in listed:
        old.update(rel.encode() + b"\0" + contents[rel] + b"\0")
    assert workspace_trust._content_hash(str(root)) == old.hexdigest()


def test_grant_trust_if_grants_only_the_expected_state(tmp_path):
    root = tmp_path / "p"
    (root / ".venastine").mkdir(parents=True)
    (root / "AGENTS.md").write_text("x")
    workspace_trust.grant_trust(str(root))
    snap = workspace_trust.trusted_snapshot(str(root))
    assert snap is not None and set(snap) == {"AGENTS.md"}
    (root / "AGENTS.md").write_text("y")
    assert workspace_trust.trusted_snapshot(str(root)) is None
    assert workspace_trust.grant_trust_if(str(root), snap) is False
    assert not workspace_trust.is_trusted(str(root))


def test_an_existing_skill_file_is_never_overwritten(project, either_route):
    """SC4: create-only. Discovery may not have seen the file (it is read
    at startup), so the open itself refuses."""
    learned = os.path.join(config_loader._user_config_dir(), "skills",
                           "learned")
    os.makedirs(learned)
    path = os.path.join(learned, "bisecting-a-flaky-test.md")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("the person's own text")

    result = propose_skill.run(_params(scope="user"))

    assert "error" in result and "already exists" in result["error"]
    with open(path, encoding="utf-8") as handle:
        assert handle.read() == "the person's own text"


@pytest.mark.skipif(not hasattr(os, "symlink") or os.name == "nt",
                    reason="symlinks need privileges on Windows")
def test_a_linked_config_folder_is_followed_once(tmp_path, monkeypatch):
    """The tier's ROOT is the person's own layout (a dotfiles repo often
    links ~/.config), so it is resolved once; only folders below it are
    refused as links."""
    real = tmp_path / "dotfiles" / "venastine"
    real.mkdir(parents=True)
    home = tmp_path / "home"
    (home / ".config").mkdir(parents=True)
    (home / ".config" / "venastine").symlink_to(real,
                                                 target_is_directory=True)

    path = propose_skill.write_skill(
        str(home / ".config" / "venastine" / "skills" / "learned"),
        "x", "text", str(home / ".config" / "venastine"))

    assert os.path.realpath(path) == str(real / "skills" / "learned" / "x.md")
    assert (real / "skills" / "learned" / "x.md").read_text() == "text"


@pytest.fixture(params=["handles", "paths"])
def either_route(request, monkeypatch):
    """Both write routes: through handles where the platform has `dir_fd`,
    and the checked-path fallback Windows takes."""
    import json_store

    if request.param == "paths":
        monkeypatch.setattr(json_store, "beneath_supported", lambda: False)
    elif not json_store.beneath_supported():
        pytest.skip("no dir_fd on this platform")
    return request.param


@pytest.mark.skipif(not hasattr(os, "symlink") or os.name == "nt",
                    reason="symlinks need privileges on Windows")
def test_a_linked_folder_on_the_way_is_refused(tmp_path, either_route):
    """Model-written text must land where the prompt said, not wherever a
    planted link points."""
    root = tmp_path / "root"
    elsewhere = tmp_path / "elsewhere"
    root.mkdir()
    elsewhere.mkdir()
    (root / "skills").symlink_to(elsewhere, target_is_directory=True)

    with pytest.raises(OSError):
        propose_skill.write_skill(str(root / "skills" / "learned"),
                                  "x", "text", str(root))

    assert not any(elsewhere.iterdir())


@pytest.mark.skipif(not hasattr(os, "symlink") or os.name == "nt",
                    reason="symlinks need privileges on Windows")
@pytest.mark.parametrize("dangling", [False, True])
def test_a_link_at_the_files_own_name_is_not_followed(tmp_path, dangling,
                                                      either_route):
    """O_EXCL refuses an existing name even when it is a link, and a
    dangling link is the case a plain O_CREAT would follow and create."""
    target = tmp_path / "target.txt"
    if not dangling:
        target.write_text("untouched")
    directory = tmp_path / "learned"
    directory.mkdir()
    (directory / "x.md").symlink_to(target)

    with pytest.raises(OSError):
        propose_skill.write_skill(str(directory), "x", "text",
                                  str(tmp_path))

    if dangling:
        assert not target.exists()
    else:
        assert target.read_text() == "untouched"


def test_a_written_skill_is_discovered_as_learned(project):
    """The end of the round trip: discovery finds it, in the `learned`
    category that /skill usage's 30-day suggestion reads (§155)."""
    from skills import usage

    workspace_trust.grant_trust(str(project))
    propose_skill.run(_params())

    skills = config_loader._discover("skills", str(project), trusted=True)

    skill = skills.get("bisecting-a-flaky-test")
    assert skill is not None
    assert skill.tier == "project" and skill.category == "learned"
    assert usage.is_learned(skill)


# ---------------------------------------------------------------------------
# SC6: the optional model check
# ---------------------------------------------------------------------------

@pytest.fixture
def judge(monkeypatch):
    """Turns the check on and records the run it would start."""
    from core import pipeline_models
    from core.loop import RunAgentLoop

    monkeypatch.setattr(config, "JUDGE_PROPOSED_SKILLS", True)
    monkeypatch.setattr(pipeline_models, "resolve", lambda role: None)
    calls = []

    def fake_run(**kwargs):
        from core import usage_view
        calls.append(dict(kwargs, source=usage_view._SCOPE.get()))
        return SimpleNamespace(text=calls_reply[0])

    calls_reply = ["Looks reasonable. Nothing steers later work."]
    monkeypatch.setattr(RunAgentLoop, "run_agent_conversation",
                        staticmethod(fake_run))
    return SimpleNamespace(calls=calls, reply=calls_reply)


_RUN = SimpleNamespace(model="main-model", provider_name="main-provider")
_MEMORY = SimpleNamespace(thread_id="parent-thread")


def test_the_model_check_is_off_by_default(project, monkeypatch):
    from core.loop import RunAgentLoop

    def boom(**kwargs):
        raise AssertionError("no model call while the check is off")

    monkeypatch.setattr(RunAgentLoop, "run_agent_conversation",
                        staticmethod(boom))
    notice = registry.approval_notice("propose_skill", _params(), None,
                                      memory=_MEMORY, parent_run=_RUN)
    assert "Model check" not in notice


def test_the_model_check_adds_its_opinion_under_the_file(project, judge):
    notice = registry.approval_notice("propose_skill", _params(), None,
                                      memory=_MEMORY, parent_run=_RUN)
    assert notice.index(propose_skill.render(_params())) < notice.index(
        "Model check (main-model, advice only, it decides nothing):")
    assert notice.endswith("Looks reasonable. Nothing steers later work.")


def test_the_check_is_one_step_with_no_tools_in_a_child_thread(
        project, judge):
    from core import usage_view
    from storage import THREAD_KIND_SUBAGENT

    propose_skill.judge_opinion(_params(), _RUN, _MEMORY)

    (call,) = judge.calls
    assert call["max_steps"] == 1
    assert call["context"].allowed_tools == set()
    assert call["system_prompt"] == propose_skill.JUDGE_SYSTEM_PROMPT
    assert call["thread_kind"] == THREAD_KIND_SUBAGENT
    assert call["thread_parent"] == "parent-thread"
    assert call["thread_agent"] == propose_skill.JUDGE_AGENT
    assert propose_skill.render(_params()) in call["user_goal"]
    assert "response_channel" not in call
    # Counted under subagents in /usage while a ledger is counting.
    with usage_view.counting(usage_view.UsageLedger()):
        propose_skill.judge_opinion(_params(), _RUN, _MEMORY)
    assert judge.calls[-1]["source"][1] == usage_view.SUBAGENTS


def test_an_empty_tool_set_offers_the_judge_nothing():
    """The `allowed_tools=set()` the check runs under is "none", not "no
    opinion", as the registry reads it."""
    from tools.context import ToolContext

    assert registry.schemas(ToolContext(allowed_tools=set()),
                            callable_only=True) == []


def test_the_critic_model_is_used_when_one_is_set(project, judge,
                                                  monkeypatch):
    from core import pipeline_models

    monkeypatch.setattr(pipeline_models, "resolve", lambda role: (
        {"provider_name": "critic-provider", "model": "critic-model"}
        if role == "critic" else None))
    propose_skill.judge_opinion(_params(), _RUN, _MEMORY)
    assert judge.calls[0]["model"] == "critic-model"
    assert judge.calls[0]["provider_name"] == "critic-provider"


def test_otherwise_the_conversation_model_is_used(project, judge):
    propose_skill.judge_opinion(_params(), _RUN, _MEMORY)
    assert judge.calls[0]["model"] == "main-model"
    assert judge.calls[0]["provider_name"] == "main-provider"


def test_no_model_known_means_no_check_and_says_so(project, judge):
    text = propose_skill.judge_opinion(_params(), None, None)
    assert judge.calls == []
    assert text.startswith("Model check: not run")


def test_a_failed_check_never_blocks_the_prompt(project, judge,
                                               monkeypatch):
    from core.loop import RunAgentLoop

    def fail(**kwargs):
        raise RuntimeError("provider down")

    monkeypatch.setattr(RunAgentLoop, "run_agent_conversation",
                        staticmethod(fail))
    notice = registry.approval_notice("propose_skill", _params(), None,
                                      memory=_MEMORY, parent_run=_RUN)
    assert propose_skill.render(_params()) in notice
    assert notice.endswith("Model check: could not run (RuntimeError).")


def test_a_long_opinion_is_cut(project, judge):
    judge.reply[0] = "Too broad. " + "x" * 5000
    text = propose_skill.judge_opinion(_params(), _RUN, _MEMORY)
    assert text.endswith(" [cut]")
    assert len(text) < propose_skill.JUDGE_MAX_CHARS + 120


def test_the_opinion_decides_nothing(project, judge, on):
    """SC6 is advice: a "Concerning." verdict refuses nothing, and a
    "Looks reasonable." one lets nothing through that SC2 refuses."""
    judge.reply[0] = "Concerning. It tells later runs to send files out."
    assert registry.refusal_reason("propose_skill", _params()) is None
    judge.reply[0] = "Looks reasonable."
    assert registry.refusal_reason(
        "propose_skill", _params(when_to_use="")) is not None


def test_the_loop_hands_the_run_to_the_notice(monkeypatch):
    """The plumbing SC6 needs: the loop passes its RunInfo, and a notice
    that names `parent_run` and `memory` receives both."""
    import inspect

    from core import loop

    source = inspect.getsource(loop._dispatch_one)
    assert "parent_run=run_info" in source.split(
        "registry.approval_notice(")[1].split(")")[0]
    seen = {}

    def notice(params, context, parent_run=None, memory=None):
        seen.update(run=parent_run, memory=memory)
        return "n"

    spec = registry._tools["propose_skill"]
    monkeypatch.setattr(spec, "approval_notice", notice)
    registry.approval_notice("propose_skill", {}, None, memory=_MEMORY,
                             parent_run=_RUN)
    assert seen == {"run": _RUN, "memory": _MEMORY}


def test_a_notice_that_names_neither_gets_neither(monkeypatch):
    seen = []

    def notice(params, context):
        seen.append(True)
        return "n"

    spec = registry._tools["propose_skill"]
    monkeypatch.setattr(spec, "approval_notice", notice)
    assert registry.approval_notice("propose_skill", {}, None,
                                    memory=_MEMORY, parent_run=_RUN) == "n"
    assert seen == [True]


def test_the_check_runs_through_the_real_loop_with_nothing_to_call(
        project, fake_storage, monkeypatch):
    """End to end with only the provider mocked: the real loop sends the
    judge's prompt, offers it no tool, and saves one subagent thread whose
    parent is the conversation the proposal came from."""
    from uuid import uuid4

    from core import loop, pipeline_models
    from core.client import StreamToken
    from storage import THREAD_KIND_SUBAGENT
    from tests.conftest import make_model_response

    monkeypatch.setattr(config, "JUDGE_PROPOSED_SKILLS", True)
    monkeypatch.setattr(pipeline_models, "resolve", lambda role: None)
    monkeypatch.setattr(loop, "api_initialization", lambda provider: object())
    sent = []

    def stream(client, provider, model, messages, system_prompt, tools,
               *rest):
        sent.append({"model": model, "system": system_prompt,
                     "tools": tools, "messages": list(messages)})
        yield StreamToken(final_response=make_model_response(
            text="Too narrow. It names one repository's layout."))

    monkeypatch.setattr(loop, "call_model_stream", stream)
    parent = uuid4()

    text = propose_skill.judge_opinion(
        _params(), _RUN, SimpleNamespace(thread_id=parent))

    assert text.endswith("Too narrow. It names one repository's layout.")
    (call,) = sent
    assert call["model"] == "main-model"
    assert not call["tools"]
    assert call["system"].startswith(propose_skill.JUDGE_SYSTEM_PROMPT)
    (child,) = fake_storage.created_threads
    assert fake_storage.thread_kind(child) == THREAD_KIND_SUBAGENT
    assert fake_storage._thread_lineage[child] == (
        parent, None, propose_skill.JUDGE_AGENT)
