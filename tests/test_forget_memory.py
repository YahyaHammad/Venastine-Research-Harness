"""
test_forget_memory.py

ROADMAP_v4 §165: the model can forget one of its own memories, and
`remember` can say when a fact stops applying.

  FM1 -- `forget` asks the user before every delete, like `remember`, and the
         prompt shows the memory's own text and the model's reason
  FM2 -- a memory is named by a label the HARNESS makes from its id, never
         one the model writes, so no two memories share a label; a label
         naming no single listed memory is refused before anyone is asked
  FM3 -- `remember` takes an optional forget_when note, kept beside the fact
         and shown with it
  FM4 -- all of it is off until `forget_memories` is turned on, and off the
         model is offered exactly what it was before
  FM5 -- conversation only: never granted to a research run or a subagent
"""

from uuid import UUID, uuid4

import pytest

import config
from memories import manager as memory_manager_module
from memories.manager import labels, manager
from tools.builtin import forget, remember
from tools.registry import ToolCallDenied, registry


@pytest.fixture(autouse=True)
def _project(monkeypatch):
    monkeypatch.setattr(
        "core.config_loader.get_project_path", lambda: "/proj/a")


@pytest.fixture
def _on(monkeypatch):
    monkeypatch.setattr(config, "FORGET_MEMORIES", True)


class _Memory:
    def __init__(self):
        self.thread_id = uuid4()


def _save(fake_storage, content, scope="project", forget_when=None):
    return fake_storage.save_memory(
        content, uuid4(), scope=scope,
        project_path="/proj/a" if scope == "project" else None,
        forget_when=forget_when)


def _label(row_id):
    return labels(manager.visible())[row_id]


def _names():
    return [schema["name"] for schema in registry.schemas()]


def _remember_schema():
    return next(schema for schema in registry.schemas()
                if schema["name"] == "remember")


# ---------------------------------------------------------------------------
# ---- FM4: off by default, and off changes nothing --------------------------
# ---------------------------------------------------------------------------

class TestOffByDefault:
    def test_the_setting_ships_off_and_the_tool_ships_allowed_and_gated(self):
        """The setting is the switch; the tool tables hold it allowed and
        approval-gated, as they hold `remember` (FM1, FM4)."""
        assert config.FORGET_MEMORIES is False
        assert config.ToolPermissions().forget is True
        assert config.ToolApprovals().forget is True

    def test_off_forget_is_not_offered(self):
        assert "forget" not in _names()
        assert not registry.is_advertised("forget")

    def test_off_remember_is_offered_exactly_what_it_was(self):
        assert _remember_schema() is remember.TOOL_SCHEMA
        assert "forget_when" not in remember.TOOL_SCHEMA["input_schema"][
            "properties"]

    def test_off_the_list_has_no_labels_and_no_notes(self, fake_storage):
        _save(fake_storage, "uses pnpm", forget_when="once the move to npm lands")

        fragment = manager.prompt_fragment()

        assert "- (this project) uses pnpm" in fragment
        assert "forget when" not in fragment
        assert "label" not in fragment

    def test_off_remember_stores_no_note_even_if_one_is_sent(
            self, fake_storage):
        remember.run({"content": "uses pnpm", "forget_when": "soon"},
                     memory=_Memory())

        assert fake_storage.list_memories("/proj/a")[0]["forget_when"] is None

    def test_off_a_forget_call_deletes_nothing(self, fake_storage):
        row = _save(fake_storage, "uses pnpm")

        result = forget.run({"label": _label(row), "reason": "x"})

        assert "off" in result["error"]
        assert len(fake_storage.list_memories("/proj/a")) == 1


# ---------------------------------------------------------------------------
# ---- FM2: labels the harness makes -----------------------------------------
# ---------------------------------------------------------------------------

def _row(hex_id):
    return {"id": UUID(hex=hex_id)}


class TestLabels:
    def test_a_label_is_m_and_the_start_of_the_id(self):
        row = _row("3f2a" + "0" * 28)

        assert labels([row]) == {row["id"]: "m3f2a"}

    def test_labels_lengthen_until_no_two_are_the_same(self):
        """The owner's condition: the harness makes them, so none repeat."""
        a, b = _row("abcd1" + "0" * 27), _row("abcd2" + "0" * 27)

        made = labels([a, b])

        assert made == {a["id"]: "mabcd1", b["id"]: "mabcd2"}

    def test_every_label_in_a_large_list_is_distinct(self):
        rows = [{"id": uuid4()} for _ in range(500)]

        made = labels(rows)

        assert len(set(made.values())) == 500

    def test_a_memory_keeps_its_label_across_lists(self):
        """From the id, not a counter: the same memory has the same label
        in a later launch, so a resumed conversation's label still means
        it."""
        a, b = _row("1111" + "0" * 28), _row("2222" + "0" * 28)

        assert labels([a])[a["id"]] == labels([b, a])[a["id"]]

    def test_on_each_listed_memory_starts_with_its_label(
            self, fake_storage, _on):
        row = _save(fake_storage, "uses pnpm")

        fragment = manager.prompt_fragment()

        assert f"- {_label(row)} (this project) uses pnpm" in fragment
        assert "call `forget` with that label" in fragment


# ---------------------------------------------------------------------------
# ---- FM3: the forget_when note ---------------------------------------------
# ---------------------------------------------------------------------------

class TestForgetWhen:
    def test_on_remember_offers_it(self, _on):
        schema = _remember_schema()

        assert "forget_when" in schema["input_schema"]["properties"]
        assert "forget_when" in schema["description"]
        assert "forget_when" not in schema["input_schema"]["required"]

    def test_on_the_note_is_stored_beside_the_fact(self, fake_storage, _on):
        remember.run({"content": "PR #12 is open",
                      "forget_when": "once PR #12 merges"}, memory=_Memory())

        row = fake_storage.list_memories("/proj/a")[0]
        assert (row["content"], row["forget_when"]) == (
            "PR #12 is open", "once PR #12 merges")

    def test_on_the_note_is_shown_with_its_fact(self, fake_storage, _on):
        _save(fake_storage, "PR #12 is open", forget_when="once PR #12 merges")

        assert "PR #12 is open (forget when: once PR #12 merges)" in (
            manager.prompt_fragment())

    def test_a_lasting_fact_carries_no_note(self, fake_storage, _on):
        _save(fake_storage, "prefers concise answers", scope="global")

        assert "forget when" not in manager.prompt_fragment()

    def test_the_note_is_one_line_and_capped(self, fake_storage, _on):
        long = "once\nthis " + "x" * 500
        remember.run({"content": "fact", "forget_when": long},
                     memory=_Memory())

        note = fake_storage.list_memories("/proj/a")[0]["forget_when"]
        assert "\n" not in note
        assert len(note) == remember.FORGET_WHEN_MAX_CHARS

    def test_the_approval_shows_the_note(self, _on):
        notice = registry.approval_prompt(
            "remember", {"content": "PR #12 is open",
                         "forget_when": "once PR #12 merges"}, None).text

        assert "forget when: 'once PR #12 merges'" in notice


# ---------------------------------------------------------------------------
# ---- FM1, FM2: the forget tool ---------------------------------------------
# ---------------------------------------------------------------------------

class TestTheTool:
    @pytest.fixture(autouse=True)
    def _setting(self, _on):
        pass

    def test_on_it_is_offered(self):
        assert "forget" in _names()

    def test_it_asks_first(self):
        assert registry.approval_needed(
            "forget", {"label": "m0000", "reason": "x"}, None) is True

    def test_the_approval_shows_the_text_and_the_reason(self, fake_storage):
        row = _save(fake_storage, "uses pnpm")

        notice = registry.approval_prompt(
            "forget", {"label": _label(row), "reason": "moved to npm"}, None).text

        assert "'uses pnpm'" in notice
        assert "because: moved to npm" in notice
        assert "/proj/a" in notice

    def test_an_approved_forget_deletes_that_memory_only(self, fake_storage):
        keep = _save(fake_storage, "prefers concise answers", scope="global")
        gone = _save(fake_storage, "uses pnpm")

        result = registry.dispatch(
            "forget", {"label": _label(gone), "reason": "moved to npm"},
            approval_callback=lambda name, params: True)

        assert result["result"] == "Forgotten: uses pnpm"
        assert [r["id"] for r in fake_storage.list_memories("/proj/a")] == [
            keep]

    def test_a_declined_forget_deletes_nothing(self, fake_storage):
        row = _save(fake_storage, "uses pnpm")

        with pytest.raises(ToolCallDenied):
            registry.dispatch(
                "forget", {"label": _label(row), "reason": "x"},
                approval_callback=lambda name, params: False)

        assert len(fake_storage.list_memories("/proj/a")) == 1

    @pytest.mark.parametrize("label", ["m0000", "pnpm", "", None, "mxyz1"])
    def test_a_label_naming_no_memory_is_refused_before_asking(
            self, fake_storage, label):
        _save(fake_storage, "uses pnpm")
        asked = []

        result = registry.dispatch(
            "forget", {"label": label, "reason": "x"},
            approval_callback=lambda name, params: asked.append(name) or True)

        assert asked == []
        assert "error" in result
        assert len(fake_storage.list_memories("/proj/a")) == 1

    def test_a_label_matching_two_memories_is_refused(self, monkeypatch):
        """A memory saved since the list was made can make an old, shorter
        label match two; a delete must name one memory exactly."""
        rows = [{"id": UUID(hex="abcd1" + "0" * 27), "content": "a"},
                {"id": UUID(hex="abcd2" + "0" * 27), "content": "b"}]
        monkeypatch.setattr(manager, "visible", lambda scope=None: rows)

        row, why = manager.find("mabcd")

        assert row is None
        assert "2 memories" in why

    def test_only_listed_memories_can_be_named(self, fake_storage,
                                                monkeypatch):
        """The labels the model was shown are the newest
        `max_injected_memories`; an older one is not on its list."""
        old = _save(fake_storage, "old fact")
        _save(fake_storage, "new fact")
        label = _label(old)
        monkeypatch.setattr(config, "MAX_INJECTED_MEMORIES", 1)

        row, why = manager.find(label)

        assert row is None

    def test_a_label_is_read_case_and_space_insensitively(self, fake_storage):
        row = _save(fake_storage, "uses pnpm")

        found, _ = manager.find(f"  {_label(row).upper()} ")

        assert found["id"] == row


# ---------------------------------------------------------------------------
# ---- FM5: conversation only ------------------------------------------------
# ---------------------------------------------------------------------------

class TestReach:
    def test_it_can_never_be_granted(self, _on):
        from tools.base import GRANT_NEVER

        assert registry.grant_policy("forget") == GRANT_NEVER

    def test_it_is_hidden_where_nothing_can_approve_it(self, _on):
        assert "forget" in registry.headless_hidden(None)

    def test_it_is_not_offered_to_a_subagent_signoff(self, _on):
        from agents.manager import AgentManager
        from tools.context import ToolContext

        assert "forget" not in AgentManager.candidate_approvals(ToolContext())


class TestTheListMatchesTheMenu:
    """A run that is not offered `forget` is not told to call it, and its
    list is the one it had before: `with_catalogs`' rule (§20 f19, #68)."""

    def test_an_agent_without_the_tool(self, fake_storage, _on):
        from tools.context import ToolContext

        _save(fake_storage, "uses pnpm", forget_when="once npm lands")
        narrow = ToolContext(allowed_tools={"get_time"})

        assert "call `forget` with that label" in manager.prompt_fragment(
            context=ToolContext())
        assert manager.prompt_fragment(context=narrow) == (
            "## Remembered\n\n- (this project) uses pnpm")

    def test_an_agents_prompt_passes_on_what_its_run_is_offered(
            self, monkeypatch, _on):
        """`system_prompt_for` holds the run's context, so it has to hand it
        over: a spawned subagent is where the two would disagree."""
        from types import SimpleNamespace

        from agents.manager import AgentManager
        from tools.context import ToolContext

        seen = []
        monkeypatch.setattr(
            manager, "prompt_fragment", lambda *args: seen.append(args) or "")
        agent = SimpleNamespace(name="a", body="b", use_memory=True,
                                use_project_context=False)
        context = ToolContext()

        AgentManager.system_prompt_for(
            agent, "base", context=context, callable_only=True, granted={"x"})

        assert seen == [(agent, context, True, {"x"})]

    def test_a_chat_with_nobody_to_ask(self, fake_storage, _on):
        from core.loop import with_memories

        _save(fake_storage, "uses pnpm")

        assert "call `forget`" in with_memories("base")
        assert with_memories("base", callable_only=True).endswith(
            "## Remembered\n\n- (this project) uses pnpm")


def test_the_module_stays_stateless():
    """The manager still holds no session state: labels are made from the
    ids every time, which is what keeps them the same across launches."""
    assert not any(isinstance(value, dict)
                   for value in vars(manager).values())
    assert memory_manager_module.LABEL_MIN_DIGITS == 4


def test_both_memory_lists_show_the_note(fake_storage, capsys):
    """FM3: the user sees the note where they prune memories, /memories in
    the TUI and `--memories` in the CLI, whatever the setting, since only a
    run with it on can have written one."""
    import cli_commands
    from memories.tui_commands import _describe

    _save(fake_storage, "PR #12 is open", forget_when="once PR #12 merges")
    row = manager.visible()[0]

    cli_commands.print_memories()

    assert _describe(row) == (
        "(project) PR #12 is open (forget when: once PR #12 merges)")
    assert "PR #12 is open  (forget when: once PR #12 merges)" in (
        capsys.readouterr().out)
