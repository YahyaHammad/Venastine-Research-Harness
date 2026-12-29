"""
tests/test_plugin_contacts.py

ROADMAP_v4 §166 (PN53-PN57). What a plugin says it reaches: the block, what a
person is asked and shown of it, what `/plugin approval <id> auto` covers, the
keys it signs in with, and the containers its tools are split over.
"""

import json
import os
import types

import pytest

import config
from core import (
    interaction,
    plugin_commands,
    plugin_contacts,
    plugin_format,
    plugin_mcp,
    plugin_relay,
    plugin_store,
    plugin_tools,
)
from core.plugin_format import PluginFormatError
from safety import policy_enforcement
from security import secrets
from tests.test_plugin_mcp import (
    LISTED,
    echo,
    listing,
    mcp_env,
    mcp_files,
    mcp_json,
)
from tests.test_plugin_mcp import call as mcp_call
from tests.test_plugin_tools import (
    Asked,
    call,
    home,
    install,
    needs_process,
    project,
    tool_files,
    tools_env,
)
from tests.test_plugins import HOST, contacts, plugin_files, run
from tools.base import GRANT_ANYWHERE, GRANT_NEVER
from tools.registry import registry

__all__ = ["home", "mcp_env", "project", "tools_env"]  # fixtures, used by name

MASTER = "a master passphrase for the test"
KEY = "key-value-for-the-test"

KEYED = """    credential:
      name: api_key
      description: Your key for the test.
"""
OPTIONAL = KEYED + "      required: false\n"

#: A second and a third tool beside `probe`, each saying what it was handed.
MORE = "".join(f"  - name: {n}\n    description: d\n"
               f"    input_schema: {{type: object}}\n" for n in ("two", "three"))
SAYS = b"""import os


def run(params, context):
    return {"network": context.network, "pid": os.getpid(),
            "keys": dict(context.credentials)}
"""


def three(reaches="", **kwargs) -> dict:
    """A plugin of three tools, `probe`, `two` and `three`."""
    return tool_files(workspace="none", more_tools=MORE, reaches=reaches,
                      code=SAYS.decode(),
                      more={"tools/two.py": SAYS, "tools/three.py": SAYS},
                      **kwargs)


def problems(files, name="words") -> str:
    with pytest.raises(PluginFormatError) as caught:
        plugin_format.validate(name, files)
    return "; ".join(caught.value.problems)


@pytest.fixture
def store(tmp_path, monkeypatch):
    """No secrets store yet, at a path of the test's own."""
    path = tmp_path / "secrets.json"
    monkeypatch.setenv("AGENT_SECRETS_FILE", str(path))
    secrets.lock()
    yield path
    secrets.lock()


# ---------------------------------------------------------------------------
# ---- one host --------------------------------------------------------------
# ---------------------------------------------------------------------------

class TestAHost:

    @pytest.mark.parametrize("text, host", [
        ("api.example.org", "api.example.org:443"),
        ("API.Example.org:8080", "api.example.org:8080"),
        ("10.0.0.5", "10.0.0.5:443"),
        ("[2001:DB8::1]", "[2001:db8::1]:443"),
        ("[2001:db8:0::1]:22", "[2001:db8::1]:22"),
        ("node_1.lab.example", "node_1.lab.example:443"),
        ("xn--bcher-kva.example", "xn--bcher-kva.example:443"),
        ("[::ffff:10.0.0.5]", "10.0.0.5:443"),
    ])
    def test_it_is_written_one_way(self, text, host):
        assert plugin_contacts.canonical(text) == host
        assert plugin_contacts.canonical(host) == host

    @pytest.mark.parametrize("text, why", [
        ("", "a host"), (None, "a host"), (7, "a host"),
        ("*.example.org", "in full"), ("*", "in full"),
        ("https://api.example.org", "https://"),
        ("api.example.org/v1", "a path"), ("me@api.example.org", "user name"),
        ("api.example.org:", "port"), ("api.example.org:0", "port"),
        ("api.example.org:70000", "port"), ("api.example.org:http", "port"),
        ("2001:db8::1", "brackets"), ("[2001:db8::1", "brackets"),
        ("[2001:db8::1]443", "brackets"),
        ("-a.example", "letters"), ("a..b", "letters"), ("a.b.", "letters"),
        ("a b.example", "letters"), ("b\u00fccher.example", "xn--"),
        ("x" * 64 + ".example", "letters"),
        ("127.0.0.1", "loopback"), ("127.1", "four numbers"),
        ("2130706433", "four numbers"), ("0x7f000001", "four numbers"),
        ("0177.0.0.1", "four numbers"), ("[::1]", "loopback"),
        ("[::ffff:127.0.0.1]", "loopback"), ("0.0.0.0", "loopback"),  # nosec B104 - a refused host, not a bind
        ("localhost", "own container"), ("db.localhost", "own container"),
        ("169.254.169.254", "metadata"), ("100.100.100.200", "metadata"),
        ("[fd00:ec2::254]", "metadata"), ("[fe80::1]", "metadata"),
        ("metadata.google.internal", "metadata"),
        ("224.0.0.1", "many machines"), ("255.255.255.255", "many machines"),
    ])
    def test_what_is_not_one_is_refused(self, text, why):
        with pytest.raises(ValueError, match=why):
            plugin_contacts.canonical(text)

    @pytest.mark.parametrize("host, private", [
        ("api.example.org:443", False), ("8.8.8.8:443", False),
        ("10.0.0.5:443", True), ("192.168.1.2:22", True),
        ("[fd12::1]:443", True), ("cluster:22", True),
    ])
    def test_your_own_network_is_told_apart(self, host, private):
        assert plugin_contacts.is_private(host) is private

    def test_the_metadata_lists_are_the_policys(self):
        """The module imports nothing of the harness's, so it holds a copy."""
        assert plugin_contacts.METADATA_HOSTS == set(
            policy_enforcement.METADATA_HOSTS)
        assert set(plugin_contacts.METADATA_NETWORKS) == set(
            policy_enforcement.METADATA_NETWORKS)


# ---------------------------------------------------------------------------
# ---- the block -------------------------------------------------------------
# ---------------------------------------------------------------------------

def block(**changes) -> str:
    """One good contact, with `changes` made; None leaves a field out."""
    spec = {"name": "web", "hosts": ["api.example.org"], "reason": "r",
            "tools": {"probe": "read"}, **changes}
    return "contacts: " + json.dumps(
        [{k: v for k, v in spec.items() if v is not None}]) + "\n"


class TestTheBlock:

    def test_it_is_read(self):
        manifest = plugin_format.validate("words", tool_files(
            reaches=contacts("probe", more=KEYED)))
        (contact,) = manifest.contacts
        assert (contact.name, contact.kind, contact.hosts, contact.tools) == (
            "web", "web", (HOST,), (("probe", "read"),))
        assert contact.credential == plugin_contacts.Credential(
            "api_key", "Your key for the test.", True)

    @pytest.mark.parametrize("changes, why", [
        ({"name": "Web"}, "name: lowercase"),
        ({"name": None}, "name: lowercase"),
        ({"kind": "cloud"}, "kind: one of web, compute, instrument, range"),
        ({"kind": ["web"]}, "kind: one of"),
        ({"reason": None}, "reason: one line"),
        ({"reason": "a\nb"}, "reason: one line"),
        ({"reason": "a\u200bb"}, "reason: one line"),
        ({"reason": "r" * 201}, "reason: one line"),
        ({"hosts": None}, "either hosts"),
        ({"host_setting": "greeting"}, "either hosts"),
        ({"hosts": []}, "1 to 16 hosts"),
        ({"hosts": "api.example.org"}, "1 to 16 hosts"),
        ({"hosts": ["a.example", "A.example:443"]}, "listed twice"),
        ({"hosts": ["cluster"]}, "use host_setting"),
        ({"hosts": ["*.example.org"]}, "in full"),
        ({"hosts": None, "host_setting": "nope"}, "string settings"),
        ({"tools": None}, "tools: each tool"),
        ({"tools": ["probe"]}, "tools: each tool"),
        ({"tools": {"probe": "write"}}, "one of read, costly, hazardous"),
        ({"tools": {"probe": None}}, "one of read, costly, hazardous"),
        ({"tools": {"nothing": "read"}}, "no tool of that name"),
        ({"kind": "range", "tools": {"probe": "costly"}},
         "on a range, a call is read or hazardous"),
        ({"kind": "instrument", "tools": {"probe": "costly"}},
         "on an instrument, a call is read or hazardous"),
        ({"methods": ["GET"]}, "methods is not a field"),
        ({"credential": "sk-1"}, "Never the key itself"),
        ({"credential": {"name": "API", "description": "d"}}, "lowercase"),
        ({"credential": {"name": "a"}}, "description: one line"),
        ({"credential": {"name": "a", "description": "d", "value": "sk-1"}},
         "value is not a field"),
        ({"credential": {"name": "a", "description": "d", "required": 1}},
         "true or false"),
    ])
    def test_what_is_wrong_is_said(self, changes, why):
        assert why in problems(tool_files(reaches=block(**changes)))

    def test_the_whole_block(self):
        assert "a list of 1 to 16" in problems(
            tool_files(reaches="contacts: {}\n"))
        two = block().replace("}]", "}, " + block()[len("contacts: ["):-1])
        assert "declared twice" in problems(tool_files(reaches=two))

    def test_two_contacts_cannot_name_one_key(self):
        text = contacts("probe", more=KEYED) + contacts(
            "probe", name="other", more=KEYED).removeprefix("contacts:\n")
        assert "hosts that take one key go in one contact" in problems(
            tool_files(reaches=text))

    def test_the_old_field_says_what_replaced_it(self):
        said = problems(plugin_files("words", extra=(
            "access: {workspace: none, network: true}\n"
            "tools:\n  - name: x\n    description: d\n"
            "    input_schema: {type: object}\n"),
            more={"tools/x.py": SAYS}))
        assert "contacts" in said and "not a field" not in said

    def test_contacts_with_nothing_that_runs_are_refused(self):
        assert "declares no tools and no MCP servers" in problems(
            plugin_files("words", extra=block(tools={"x": "read"})))

    def test_a_host_from_a_setting(self):
        reaches = block(hosts=None, host_setting="greeting")
        # The setting's own default has to be a host, or empty.
        good = tool_files(reaches=reaches)
        good["plugin.yaml"] = good["plugin.yaml"].replace(
            b"default: hello", b'default: ""')
        manifest = plugin_format.validate("words", good)
        (contact,) = manifest.contacts
        assert contact.reaches({"greeting": ""}) == ()
        assert contact.reaches({"greeting": "Cluster:2222"}) == ("cluster:2222",)
        assert contact.reaches({"greeting": "not a host"}) == ()
        bad = {**good, "plugin.yaml": good["plugin.yaml"].replace(
            b'default: ""', b"default: 127.0.0.1")}
        assert "settings.greeting.default" in problems(bad)

    def test_the_level_is_the_highest_any_contact_gives(self):
        text = contacts("probe", "two") + contacts(
            "probe", name="other", level="hazardous").removeprefix("contacts:\n")
        manifest = plugin_format.validate("words", three(text))
        assert plugin_contacts.level(manifest, "probe") == "hazardous"
        assert plugin_contacts.level(manifest, "two") == "read"
        assert plugin_contacts.level(manifest, "three") is None


class TestAServersContacts:

    def test_a_server_that_reaches_anything_lists_every_tool(self):
        said = problems(mcp_files(reaches=contacts("echo")), "notes")
        assert "mcpServers.notes.tools.sleep" in said
        assert "one process serves both" in said
        plugin_format.validate("notes", mcp_files(reaches=contacts(*LISTED)))

    def test_its_environment_names_only_its_own_credentials(self):
        servers = mcp_json(more={"env": {"NOTES_MODE": "Bearer ${api_key}"}})
        manifest = plugin_format.validate("notes", mcp_files(
            servers=servers, reaches=contacts(*LISTED, more=KEYED)))
        server = manifest.servers[0]
        assert server.credentials == {"api_key"}
        assert server.environment({"api_key": KEY}) == {
            "NOTES_MODE": f"Bearer {KEY}"}
        # One with no value is left out, not handed over as its own name.
        assert server.environment({}) == {}
        assert "is not a credential of a contact" in problems(
            mcp_files(servers=servers, reaches=contacts(*LISTED)), "notes")

    @pytest.mark.parametrize("value", ["${", "${API}", "${a b}", "x ${a.b} y"])
    def test_anything_else_in_braces_is_refused(self, value):
        assert "stands for a credential" in problems(mcp_files(
            servers=mcp_json(more={"env": {"NOTES_MODE": value}})), "notes")


# ---------------------------------------------------------------------------
# ---- the grant -------------------------------------------------------------
# ---------------------------------------------------------------------------

class TestTheGrantHoldsHosts:

    @needs_process
    def test_the_question_shows_each_contact_and_what_holds_it(
            self, tools_env, tmp_path):
        install(tmp_path, tool_files(reaches=contacts("probe", more=KEYED)))
        asked = Asked(False)
        call({"action": "echo"}, channel=asked.channel)
        body = asked.requests[0].payload["body"]
        assert f"web: {HOST}. What the test looks up." in body
        assert "Used by probe (read)." in body
        assert "Needs your key api_key" in body
        assert plugin_tools.hosts_phrase() in body

    def _again(self, tmp_path, answer, reaches):
        """Installed and allowed with one host, then updated."""
        install(tmp_path, tool_files(network=True))
        assert call({"action": "echo"}, channel=Asked().channel)["network"]
        install(tmp_path, tool_files(reaches=reaches))
        asked = Asked(answer)
        first = call({"action": "echo"}, channel=asked.channel)
        call({"action": "echo"}, channel=asked.channel)
        assert len(asked.requests) == 1  # either answer is kept
        return first, asked.requests[0].payload["body"]

    NEW = contacts("probe").replace("[api.example.org]",
                                    "[api.example.org, new.example.org]")

    @needs_process
    def test_an_update_that_adds_a_host_asks_again(self, tools_env, tmp_path):
        result, body = self._again(tmp_path, True, self.NEW)
        assert result["network"] is True and result["access"] == "read"
        assert "now also asks for new.example.org:443, which" in body

    @needs_process
    def test_a_no_to_it_takes_the_network_and_not_the_workspace(
            self, tools_env, tmp_path):
        result, _ = self._again(tmp_path, False, self.NEW)
        assert result["network"] is False and result["access"] == "read"

    @needs_process
    def test_with_nobody_there_the_new_host_means_no_network(
            self, tools_env, tmp_path):
        install(tmp_path, tool_files(network=True))
        call({"action": "echo"}, channel=Asked().channel)
        install(tmp_path, tool_files(reaches=self.NEW))
        result = call({"action": "echo"})
        assert (result["network"], result["access"]) == (False, "read")
        assert "Not asked about here yet: new.example.org:443" in run(
            "info words").text

    @needs_process
    def test_an_update_that_only_drops_a_host_asks_nothing(
            self, tools_env, tmp_path):
        install(tmp_path, tool_files(reaches=self.NEW))
        call({"action": "echo"}, channel=Asked().channel)
        install(tmp_path, tool_files(network=True))
        asked = Asked()
        assert call({"action": "echo"}, channel=asked.channel)["network"]
        assert asked.requests == []

    @needs_process
    def test_a_new_credential_is_asked_about_too(self, tools_env, tmp_path):
        _, body = self._again(tmp_path, True, contacts("probe", more=OPTIONAL))
        assert "now also asks for api_key, which" in body

    @needs_process
    def test_changing_the_setting_that_holds_the_host_asks_again(
            self, tools_env, tmp_path):
        files = tool_files(reaches=block(hosts=None, host_setting="greeting"))
        files["plugin.yaml"] = files["plugin.yaml"].replace(
            b"default: hello", b'default: ""')
        body = install(tmp_path, files).asked[0][1]
        assert "nowhere until you set greeting" in body
        asked = Asked()
        assert call({"action": "echo"}, channel=asked.channel)["network"] is False
        assert "reaches nothing until you set greeting" in run(
            "access words network on").text
        assert "is a host this plugin reaches" in run(
            "config words greeting https://x.example").text
        run("config words greeting cluster:2222")
        assert call({"action": "echo"}, channel=asked.channel)["network"] is True
        assert "cluster:2222 (on your own network)" in \
            asked.requests[-1].payload["body"]
        run("config words greeting other.example")
        assert call({"action": "echo"})["network"] is False

    def test_a_grant_of_some_of_the_hosts_is_no_network(self):
        declared = {"workspace": "none", "network": True,
                    "hosts": ["a:443", "b:443"], "credentials": ["k"]}
        granted = {"workspace": "none", "hosts": ["a:443"], "private": [],
                   "credentials": ["k"], "asked": ["a:443", "b:443", "k"]}
        assert plugin_tools.capped(granted, declared) == plugin_tools.NO_GRANT


# ---------------------------------------------------------------------------
# ---- levels and auto-approval ----------------------------------------------
# ---------------------------------------------------------------------------

LEVELS = (contacts("probe") + contacts("two", name="job", level="costly")
          .removeprefix("contacts:\n"))
RISKY = LEVELS + contacts("three", name="lab", level="hazardous"
                          ).removeprefix("contacts:\n")


def asks(tool, plugin="words") -> bool:
    return registry.approval_needed(f"plugin__{plugin}__{tool}", {}, None)


class TestAutoApproval:

    def test_it_covers_read_and_costly_and_never_hazardous(
            self, tools_env, tmp_path):
        body = install(tmp_path, three(RISKY)).asked[0][1]
        assert "but never for three, marked hazardous" in body
        assert all(asks(t) for t in ("probe", "two", "three"))
        said = run("approval words auto").text
        assert "probe, two now run without asking" in said
        assert "three still asks each time: hazardous" in said
        assert [asks(t) for t in ("probe", "two", "three")] == [
            False, False, True]
        assert "three always asks: hazardous" in run("approval words").text
        plugin_tools.refresh()   # a new session registers the same
        assert [asks(t) for t in ("probe", "two", "three")] == [
            False, False, True]
        run("approval words ask")
        assert all(asks(t) for t in ("probe", "two", "three"))

    def test_nothing_else_answers_for_a_hazardous_call(self, tools_env,
                                                       tmp_path):
        install(tmp_path, three(RISKY))
        policy = {t: registry._tools[f"plugin__words__{t}"].grant_policy
                  for t in ("probe", "three")}
        assert policy == {"probe": GRANT_ANYWHERE, "three": GRANT_NEVER}

    def test_a_tool_that_contacts_nothing_is_covered(self, tools_env, tmp_path):
        install(tmp_path, three())
        run("approval words auto")
        assert not asks("three")

    def test_a_plugin_of_only_hazardous_tools_has_nothing_to_cover(
            self, tools_env, tmp_path):
        body = install(tmp_path, tool_files(
            reaches=contacts("probe", level="hazardous"))).asked[0][1]
        assert "asks you first, always for probe, marked hazardous" in body
        assert "no tool this can cover: probe is hazardous" in run(
            "approval words auto").text
        assert asks("probe")

    def test_an_update_that_raises_a_level_or_adds_a_tool_asks(
            self, tools_env, tmp_path):
        install(tmp_path, tool_files(network=True))
        run("approval words auto")
        assert not asks("probe")
        install(tmp_path, three(contacts("probe", level="costly")))
        assert asks("probe") and asks("two")
        assert "probe, three, two asks too, new or changed" in run(
            "info words").text
        run("approval words auto")
        assert not asks("probe") and not asks("two")


# ---------------------------------------------------------------------------
# ---- keys ------------------------------------------------------------------
# ---------------------------------------------------------------------------

@pytest.fixture
def keyed(tools_env, tmp_path, store):
    """A plugin whose `probe` signs in with a key and whose `two` contacts
    another host, granted both."""
    install(tmp_path, three(contacts("probe", more=KEYED) + contacts(
        "two", name="other").removeprefix("contacts:\n").replace(
            "api.example.org", "other.example.org")))
    run("access words network on")
    return store


class TestKeys:

    @needs_process
    def test_a_key_is_given_kept_encrypted_and_handed_to_its_own_tool(
            self, keyed):
        assert "not given, and its tools need it" in run("key words").text
        rec = run("key words api_key", typed=[MASTER, KEY])
        assert [t for t, _ in rec.secret_asks] == [
            "Choose a master passphrase",
            "api_key for the plugin words"]
        assert "Kept api_key" in rec.text and KEY not in rec.text
        assert secrets.names() == ["plugin.words.api_key"]
        assert KEY not in keyed.read_text()
        assert call({})["keys"] == {"api_key": KEY}
        assert call({}, tool="two")["keys"] == {}
        assert "api_key: given" in run("info words").text

    @needs_process
    def test_nothing_of_the_key_is_in_the_plugins_store_or_argv(self, keyed):
        run("key words api_key", typed=[MASTER, KEY])
        call({})
        for folder, _, names in os.walk(plugin_store.store_dir()):
            for name in names:
                with open(os.path.join(folder, name), "rb") as handle:
                    assert KEY.encode() not in handle.read()
        for runner in plugin_tools._runners.values():
            assert KEY not in " ".join(map(str, runner.proc.args))
            assert KEY not in json.dumps(runner._init())

    @needs_process
    def test_a_missing_required_key_refuses_and_names_the_command(self, keyed):
        assert "/plugin key words api_key asks for it" in call({})["error"]
        assert "keys" in call({}, tool="two")

    @needs_process
    def test_a_locked_store_is_opened_at_the_first_call(self, keyed):
        run("key words api_key", typed=[MASTER, KEY])
        secrets.lock()
        asked = Asked(MASTER)
        assert call({}, channel=asked.channel)["keys"] == {"api_key": KEY}
        assert [r.kind for r in asked.requests] == [interaction.SECRET]
        call({}, channel=asked.channel)
        assert len(asked.requests) == 1

    def test_with_nobody_there_a_locked_store_refuses(self, keyed):
        run("key words api_key", typed=[MASTER, KEY])
        secrets.lock()
        assert "nobody is here" in call({})["error"]

    @pytest.mark.parametrize("typed, why", [
        (None, "was not given"), ("wrong", "did not open")])
    def test_no_passphrase_or_a_wrong_one_refuses(self, keyed, typed, why):
        run("key words api_key", typed=[MASTER, KEY])
        secrets.lock()
        assert why in call({}, channel=Asked(typed).channel)["error"]

    @needs_process
    def test_an_optional_key_is_done_without(self, tools_env, tmp_path, store):
        install(tmp_path, three(contacts("probe", more=OPTIONAL)))
        run("access words network on")
        assert "not given; optional" in run("key words").text
        assert call({})["keys"] == {}
        run("key words api_key", typed=[MASTER, KEY])
        secrets.lock()
        assert call({})["keys"] == {}
        # Dismissed once, it is not asked about again this session.
        asked = Asked(None)
        for _ in range(2):
            assert call({}, channel=asked.channel)["keys"] == {}
        assert len(asked.requests) == 1

    @needs_process
    def test_no_key_goes_to_a_plugin_refused_the_network(self, keyed):
        run("key words api_key", typed=[MASTER, KEY])
        run("access words network off")
        assert call({}) | {"pid": 0} == {"network": False, "pid": 0, "keys": {}}

    def test_forget_takes_it_back(self, keyed):
        run("key words api_key", typed=[MASTER, KEY])
        secrets.lock()
        assert "stayed locked" in run("key words api_key --forget").text
        assert "Removed api_key" in run("key words api_key --forget",
                                        typed=[MASTER]).text
        assert secrets.names() == []
        assert "has not been given" in call({})["error"]

    def test_one_deleted_with_secrets_is_known_to_be_gone(self, keyed):
        run("key words api_key", typed=[MASTER, KEY])
        secrets.delete("plugin.words.api_key")
        assert "has not been given" in call({})["error"]
        assert "not given" in run("key words").text

    @pytest.mark.parametrize("typed, why", [
        ([], "No passphrase was chosen"),
        ([MASTER], "Nothing was entered")])
    def test_a_prompt_dismissed_keeps_nothing(self, keyed, typed, why):
        assert why in run("key words api_key", typed=typed).text
        assert "not given" in run("key words").text

    @pytest.mark.parametrize("line, why", [
        ("key", "never typed here"),
        ("key words api_key sk-123", "never typed here"),
        ("key words nope", "uses no key called nope. Its keys: api_key"),
        ("key nobody", "is not installed"),
    ])
    def test_what_it_cannot_do_is_said(self, keyed, line, why):
        rec = run(line)
        assert why in rec.text and rec.secret_asks == []

    def test_a_plugin_without_one(self, tools_env, tmp_path):
        install(tmp_path, tool_files())
        assert "words uses no keys" in run("key words").text

    def test_another_plugin_of_the_name_starts_with_none(self, keyed, tmp_path):
        """PN48's rule: the names kept beside the plugin are its own, so a
        key given to one is never handed to the next that takes its name."""
        run("key words api_key", typed=[MASTER, KEY])
        record = plugin_store.installed()["words"]
        assert plugin_store.stored_credentials(
            "words", record.id, origin="git:elsewhere") == set()
        assert plugin_store.stored_credentials("words", "math/words") == set()

    def test_purge_removes_them_and_says_what_a_locked_store_kept(self, keyed):
        run("key words api_key", typed=[MASTER, KEY])
        assert "/secrets delete" not in run("uninstall words --purge").text
        assert secrets.names() == []

    def test_purge_over_a_locked_store(self, keyed):
        run("key words api_key", typed=[MASTER, KEY])
        secrets.lock()
        assert "/secrets delete plugin.words.api_key removes it" in run(
            "uninstall words --purge").text

    def test_the_panel_offers_each_key(self, keyed):
        assert plugin_commands.completions("key words ") == [
            ("plugin key words api_key", "Your key for the test.")]


#: Fails with the key across the 2,000th character of its error, and prints it
#: across the 4,096 a line is read in and the 4,000 the harness keeps.
SPILLS = """import sys


def run(params, context):
    key = context.credentials["api_key"]
    if params.get("print"):
        sys.stderr.write("a" * 4085 + key + "b" * 3990 + "\\n")
        sys.stderr.flush()
        import os
        os._exit(3)
    raise RuntimeError("x" * (2000 - 45 - len("RuntimeError: ")) + "y" * 35
                       + key + "z" * 50)
"""


def pieces(text: str) -> list:
    """Every run of six characters of the key that `text` holds."""
    return [KEY[i:i + 6] for i in range(len(KEY) - 5) if KEY[i:i + 6] in text]


class TestCleanedBeforeItIsCut:
    """The output policy matches only text it can see whole, so it reads
    what a plugin printed or failed with before that is cut."""

    @pytest.fixture
    def spills(self, tools_env, tmp_path, store):
        install(tmp_path, tool_files(workspace="none", code=SPILLS,
                                     reaches=contacts("probe", more=KEYED)))
        run("access words network on")
        run("key words api_key", typed=[MASTER, KEY])

    @needs_process
    def test_a_failed_calls_error(self, spills):
        error = call({})["error"]
        assert "RuntimeError: xxx" in error and "[REDACTED" in error
        assert len(error) < plugin_tools.MAX_ERROR_CHARS + 100
        assert not pieces(error)

    @needs_process
    def test_what_a_runner_that_died_had_printed(self, spills):
        error = call({"print": True})["error"]
        assert "the runner exited" in error and "bbb" in error
        assert not pieces(error)

    def test_what_a_server_had_printed(self, tmp_path, keyed):
        run("key words api_key", typed=[MASTER, KEY])
        log = tmp_path / "log"
        log.write_text("a" * 9000 + KEY + "b" * 3990, encoding="utf-8")
        server = object.__new__(plugin_mcp.Server)
        with open(log, "r+", encoding="utf-8") as server.errlog:
            tail = server.stderr_tail()
        assert len(tail) == plugin_mcp.MAX_STDERR_CHARS
        assert not pieces(tail)


class TestBothShellsAsk:
    """`/plugin key` through each shell's own handler, so neither lends it a
    prompt that shows what is typed or that never answers."""

    @needs_process
    def test_the_cli_reads_it_masked(self, keyed, capsys):
        import cli_commands

        typed = [MASTER, KEY]
        session = types.SimpleNamespace(
            ask=pytest.fail, ask_masked=lambda prompt: typed.pop(0))
        cli_commands._cmd_plugin(session, "key words api_key")
        out = capsys.readouterr().out
        assert "Your key for the test." in out and "Kept api_key" in out
        assert KEY not in out and MASTER not in out
        assert call({})["keys"] == {"api_key": KEY}

    def test_an_interrupted_cli_prompt_keeps_nothing(self, keyed, capsys):
        import cli_commands

        def interrupted(prompt):
            raise KeyboardInterrupt

        cli_commands._cmd_plugin(types.SimpleNamespace(
            ask=pytest.fail, ask_masked=interrupted), "key words api_key")
        assert "nothing was kept" in capsys.readouterr().out

    @needs_process
    def test_the_tui_asks_from_a_worker_with_the_masked_screen(self, keyed):
        from tui import app

        typed, said, workers = [MASTER, KEY], [], []
        fake = types.SimpleNamespace(
            _transcript=types.SimpleNamespace(write_system=said.append,
                                              write_error=said.append),
            call_from_thread=lambda write, line: write(line),
            ask_secret_blocking=lambda title, body, label: typed.pop(0),
            run_worker=lambda work, **kwargs: workers.append((work, kwargs)))
        app._cmd_plugin(fake, "key words api_key")
        ((work, kwargs),) = workers
        assert kwargs["thread"] is True and said == []
        work()
        assert "Kept api_key" in said[-1] and KEY not in " ".join(said)
        assert call({})["keys"] == {"api_key": KEY}


class TestAServersKey:

    @pytest.fixture
    def served(self, mcp_env, tmp_path, store):
        servers = mcp_json(more={"env": {"NOTES_MODE": "Bearer ${api_key}"}})
        files = mcp_files(servers=servers,
                          reaches=contacts(*LISTED, more=KEYED))
        install(tmp_path, files, name="notes")
        run("access notes network on")
        run("key notes api_key", typed=[MASTER, KEY])

    @needs_process
    def test_it_is_in_the_servers_environment_and_nowhere_else(self, served):
        assert echo()["mode"] == f"Bearer {KEY}"
        (server,) = plugin_mcp._servers.values()
        assert KEY not in json.dumps(server._spec())
        for folder, _, names in os.walk(server.tmp):
            for name in names:
                with open(os.path.join(folder, name), "rb") as handle:
                    assert KEY.encode() not in handle.read()

    @needs_process
    def test_a_new_key_starts_the_server_again(self, served):
        pid = echo()["pid"]
        assert echo()["pid"] == pid
        run("key notes api_key", typed=["another"])
        again = echo()
        assert again["mode"] == "Bearer another" and again["pid"] != pid

    def test_without_it_the_call_is_refused(self, served):
        run("key notes api_key --forget")
        assert "has not been given" in mcp_call("echo")["error"]

    def test_the_containers_argv_never_holds_it(self, served, monkeypatch,
                                                tmp_path):
        monkeypatch.setattr(config, "PLUGIN_TOOL_ISOLATION", "container")
        monkeypatch.setattr(plugin_tools, "container_problem", lambda: None)
        record = plugin_store.installed()["notes"]
        manifest = plugin_format.read_installed(record.root, "notes")
        server = plugin_mcp.Server(
            record, manifest, manifest.servers[0],
            {**plugin_tools.NO_GRANT, "network": True, "hosts": [HOST]},
            {}, {"api_key": KEY})
        spec = tmp_path / "serve.json"
        spec.write_text("{}")
        argv, _, _ = server._launch(str(spec))
        assert KEY not in " ".join(argv)

    def test_the_relay_takes_it_out_of_the_servers_environment(
            self, monkeypatch):
        seen = {}

        class Child:
            stdin = stdout = None

        def popen(argv, **kwargs):
            seen["env"] = dict(os.environ)
            raise OSError("stop here")

        monkeypatch.setenv(plugin_relay.CREDENTIALS, "{}")
        monkeypatch.setattr(plugin_relay.subprocess, "Popen", popen)
        with pytest.raises(OSError, match="stop here"):
            plugin_relay.relay(10, 1, ["x"])
        assert plugin_relay.CREDENTIALS not in seen["env"]


# ---------------------------------------------------------------------------
# ---- one container for the tools that share their contacts -----------------
# ---------------------------------------------------------------------------

class TestTheSplit:

    @needs_process
    def test_tools_with_other_contacts_run_apart(self, tools_env, tmp_path):
        install(tmp_path, three(contacts("probe", "two")))
        run("access words network on")
        probe, two, three_ = (call({}, tool=t)
                              for t in ("probe", "two", "three"))
        assert probe["pid"] == two["pid"] != three_["pid"]
        assert (probe["network"], three_["network"]) == (True, False)
        assert set(plugin_tools._runners) == {
            ("words", ("web",)), ("words", ())}

    @needs_process
    def test_stopping_the_plugin_stops_each(self, tools_env, tmp_path):
        install(tmp_path, three(contacts("probe")))
        call({})
        call({}, tool="three")
        procs = [r.proc for r in plugin_tools._runners.values()]
        assert len(procs) == 2
        plugin_tools.stop("words")
        assert plugin_tools._runners == {}
        assert all(p.poll() is not None for p in procs)

    def test_a_server_gets_only_its_own_contacts(self):
        servers = {"mcpServers": {
            "one": dict(mcp_json()["mcpServers"]["notes"],
                        tools=listing(["echo"])),
            "two": dict(mcp_json()["mcpServers"]["notes"],
                        tools=listing(["sleep"]))}}
        manifest = plugin_format.validate("notes", mcp_files(
            servers=servers, reaches=contacts("echo", more=KEYED)))
        whole = plugin_tools.declared_grant(manifest, {})
        one, two = (plugin_mcp.scoped(manifest, s, whole, {})
                    for s in manifest.servers)
        assert (one["hosts"], one["credentials"]) == ([HOST], ["api_key"])
        assert (two["network"], two["hosts"], two["credentials"]) == (
            False, [], [])
