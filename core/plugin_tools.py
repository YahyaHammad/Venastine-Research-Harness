"""
core/plugin_tools.py

ROADMAP_v4 §166, slice 2 (PN20-PN26). A plugin's tools: named
`plugin__<plugin>__<tool>`, declared in its manifest, and run by the
harness's own runner (core/plugin_runner.py) in a container of the plugin's
own -- or, under `plugin_tool_isolation: process`, as a process of its own.

WHAT THE OWNER DECIDED, AND WHERE EACH IS HELD

  a container by contacts     `Runner`, one per plugin per session for the
                              tools that share their contacts (PN57), from
                              `sandbox_image` through the shell's own
                              `_docker_argv` (PN24). Never an image a plugin
                              names.
  no workspace by default     `_grant`: the manifest's `access` and
                              `contacts` are a ceiling; what a project
                              grants is asked the first time a tool of the
                              plugin runs there, and `/plugin access`
                              changes it (PN21, PN54).
  a result of bounded length  `plugin_result.bounded` (PN60).
  calls ask first             the base approval default of every tool,
                              unless `/plugin approval <id> auto` (PN23),
                              which never covers a hazardous one (PN55).
  the process fallback        `process` isolation; on Linux the runner
                              confines itself or refuses (PN25).
  locked dependencies         `build_deps`, at install, after the yes
                              (PN22).

WHY THE PREFIX CAN BE TRUSTED HERE AND NOT FOR MCP. A plugin name holds no
`_` and a tool name no `__`, so `plugin__<plugin>__<tool>` splits one way
only, and names are unique among installed plugins (PN17). Registration
still refuses a name already registered rather than overwrite one.

WHAT A TOOL CANNOT DO in this version: call the model, call another tool,
or ask you anything. The runner hands it params and settings and takes a
JSON result back, and that is the whole interface.
"""

import collections
import json
import logging
import os
import platform
import queue
import secrets
import shutil
import signal
import subprocess  # nosec B404 - starts the harness's own runner and pip, list form
import sys
import sysconfig
import tempfile
import threading
import time
from typing import Optional

import config
from core import (
    interaction,
    plugin_contacts,
    plugin_credentials,
    plugin_format,
    plugin_network,
    plugin_result,
    plugin_store,
)
from core.plugin_format import PluginFormatError
from safety.policy_enforcement import redact_output_text
from security import permissions, sandbox
from tools.base import BUDGET_IO, GRANT_ANYWHERE, GRANT_NEVER, ToolSpec

logger = logging.getLogger(__name__)

HARNESS_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUNNER = os.path.join(HARNESS_ROOT, "core", "plugin_runner.py")
CONFINE = os.path.join(HARNESS_ROOT, "security", "confine.py")

#: Where things are inside a plugin's container.
RUNNER_INSIDE = "/venastine/plugin_runner.py"
PLUGIN_INSIDE = "/plugin"
DEPS_INSIDE = "/plugin-deps"
REQUIREMENTS_INSIDE = "/plugin-req/requirements.txt"

CONTAINER, PROCESS = "container", "process"
ISOLATIONS = (CONTAINER, PROCESS)

#: A runner nobody has called for this long exits; the next call starts
#: another. The backstop for a container whose harness vanished, beside
#: the measured one: killing `docker run -i`'s client ended the container
#: within a second under Docker 29.7.2 and Podman 5.7 (2026-11-09).
IDLE_EXIT_S = 1800
#: The protocol's longest line from a runner: its result bound plus the
#: envelope. A longer one is a runner not speaking the protocol.
MAX_REPLY_BYTES = 1_100_000
MAX_STDERR_CHARS = 4000
#: How long to wait for the rest of what an exited runner printed. Its replies
#: and its stderr are two pipes read by two threads, so the end of one says
#: nothing about the other. Bounded, because a process the plugin started can
#: hold stderr open after the runner is gone.
LAST_OUTPUT_WAIT_S = 2
#: How much of a tool's own error text a result keeps. The runner sends far
#: more, so the output policy reads the text before this cuts it.
MAX_ERROR_CHARS = 2000
#: A dependency build: pip resolving and unpacking a full lock.
BUILD_TIMEOUT_S = 900

PIP_FLAGS = ("--no-cache-dir", "--disable-pip-version-check", "--no-input",
             "--require-hashes", "--only-binary=:all:",
             "--no-warn-script-location", "--progress-bar", "off")


def isolation() -> str:
    return config.PLUGIN_TOOL_ISOLATION


def confined_here() -> bool:
    """Whether `process` isolation can enforce a grant on this OS (PN25):
    Linux, where the runner puts up Landlock and seccomp or refuses. The
    modal warns everywhere else."""
    return sys.platform.startswith("linux")


# ---- what the modal and /plugin info say ---------------------------------

def holds_hosts() -> bool:
    """Whether a plugin's code is held to its hosts where it runs now
    (PN61, PN65)."""
    return isolation() == CONTAINER or confined_here()


def hosts_phrase() -> str:
    """What holds the list of hosts a person is reading. Everywhere the
    list is shown, this is shown with it."""
    if holds_hosts():
        return "It can reach these and nothing else."
    return (f"NOTHING HOLDS IT TO THIS LIST on "
            f"{platform.system() or 'this system'} without a container: its "
            f"code can reach any address you can.")


def access_phrase(workspace: str, hosts) -> str:
    parts = {"none": "no workspace access", "read": "read access to the "
             "workspace", "write": "read and write access to the workspace"}
    return parts[workspace] + (f", and the network for {', '.join(hosts)}"
                               if hosts else ", and no network")


def where_phrase() -> str:
    """Where a plugin's tools run, in the words the modal uses."""
    if isolation() == CONTAINER:
        return (f"in a container of their own, from {config.SANDBOX_DOCKER_IMAGE} "
                f"(sandbox_image), with the shell's memory, CPU and "
                f"process limits")
    if confined_here():
        return ("as a process of their own on this computer "
                "(plugin_tool_isolation: process), which Landlock and seccomp "
                "hold to what you grant; if they cannot, every call is refused")
    return ("as a process of their own on this computer "
            "(plugin_tool_isolation: process). NOTHING ENFORCES WHAT YOU "
            f"GRANT on {platform.system() or 'this system'}: the walls that "
            "hold a grant are Linux's, so its tools can read, write and send "
            "anything you can")


# ---- registration --------------------------------------------------------

_registered: dict = {}        # plugin name -> {full name: (tool, level)}
_lock = threading.RLock()


def _bounded(text: str) -> str:
    collapsed = " ".join(str(text).split())
    most = plugin_format.MAX_TOOL_DESCRIPTION_CHARS
    return collapsed if len(collapsed) <= most else (
        collapsed[:most - 1].rstrip() + chr(0x2026))


def schema_for(record, tool) -> dict:
    """A tool's schema as the model reads it. For one an MCP server serves
    (PN28), the description mcp.json lists, its title composed in as
    mcp_client's registration composes a server's."""
    description = getattr(tool, "model_description", tool.description)
    return {
        "name": plugin_format.tool_name(record.name, tool.name),
        "description": _bounded(f"[plugin: {record.id}] {description}"),
        "input_schema": tool.input_schema,
    }


def available() -> bool:
    """Whether a tool of a plugin can run here at all, so one that cannot
    is not advertised: a container needs Docker or Podman, running Linux
    containers."""
    return isolation() == PROCESS or container_problem() is None


def container_problem() -> Optional[str]:
    """Why no plugin container can start here, or None. The sandbox image
    is a Linux one, and Docker Desktop on Windows can answer every probe
    while it runs only Windows containers."""
    if not sandbox.is_docker_available():
        return ("neither Docker nor Podman is available. Start one, or set "
                "plugin_tool_isolation: process in config.yaml")
    if not sandbox.runs_linux_containers():
        return ("Docker here runs Windows containers, and the sandbox image "
                "is a Linux one. Switch Docker Desktop to Linux containers, "
                "or set plugin_tool_isolation: process in config.yaml")
    return None


def reinstall_command(record) -> str:
    """The `/plugin install` that fetches `record` again from where it
    came from: a marketplace id answers from the marketplace, which for a
    plugin from Git or a folder would be another plugin of the same name."""
    source = record.source
    kind = source.get("kind")
    if kind == "folder":
        return f"/plugin install --from {source.get('path') or '<its folder>'}"
    if kind == "git":
        path = source.get("path")
        return (f"/plugin install --from {source.get('url', '<its url>')}"
                + (f" --path {path}" if path else ""))
    return f"/plugin install {record.id}"


def disabled_here(record) -> Optional[str]:
    """Why `record`'s tools are refused in this session's project, or None:
    turned off there, by this session or another one sharing the store,
    whose registered tools are otherwise still this session's to call."""
    from core import config_loader
    project = config_loader.get_project_path()
    if project and record.name in plugin_store.disabled_in(project):
        return (f"{record.id} is turned off in this project (/plugin enable "
                f"{record.id} turns it back on)")
    return None


def _notice(plugin_name: str):
    def notice(params, context) -> str:
        record = plugin_store.installed().get(plugin_name)
        if record is None:
            return ""
        return (f"Runs code from the plugin {record.id}, {where_phrase()}. "
                f"/plugin approval {record.id} auto stops these questions.")
    return notice


def _always(tool_name: str, params: dict) -> bool:
    return True


def _covered(auto: dict, tool: str, level: Optional[str]) -> bool:
    """Whether `/plugin approval <id> auto`, which covered `auto`, answers
    for `tool` at `level` (PN55). Never for a hazardous one, and not for one
    whose level is no longer what it was when you said so."""
    return (level != plugin_contacts.LEVELS[-1]
            and tool in auto and auto[tool] == level)


def auto_scope(manifest) -> tuple:
    """({tool: level} that auto-approval may cover, [hazardous tools])."""
    levels = {t.name: plugin_contacts.level(manifest, t.name)
              for t in (*manifest.tools, *manifest.mcp_tools)}
    top = plugin_contacts.LEVELS[-1]
    return ({t: v for t, v in levels.items() if v != top},
            sorted(t for t, v in levels.items() if v == top))


def register_all(registry, project_path: Optional[str]) -> list:
    """Register the tools of every plugin that loads in `project_path`.
    Returns the names registered."""
    if not plugin_store.enabled():
        return []
    names = []
    with _lock:
        for record in plugin_store.loadable(project_path):
            try:
                manifest = plugin_format.read_installed(record.root,
                                                        record.name)
            except (OSError, UnicodeDecodeError, PluginFormatError) as exc:
                logger.warning("Plugin %s's tools are not loading: its "
                               "manifest cannot be read (%s).", record.id, exc)
                continue
            if not manifest.has_code:
                continue
            auto = plugin_store.auto_tools(
                record.name, record.id, origin=plugin_store.origin(record))
            handlers = [(tool, _handler(record.name, tool.name))
                        for tool in manifest.tools]
            if manifest.servers:
                # Slice 3 (PN28). Registered from the listing; no server
                # starts until a call of one of its tools.
                from core import plugin_mcp
                handlers += [(tool, plugin_mcp.handler(record.name,
                                                       server.name, tool.name))
                             for server in manifest.servers
                             for tool in server.tools]
            for tool, handler in handlers:
                name = plugin_format.tool_name(record.name, tool.name)
                if registry.is_registered(name):
                    logger.warning("Plugin tool %s is already registered; "
                                   "skipping it.", name)
                    continue
                # The approval default BEFORE the tool exists, so there is
                # no moment it is callable without one (mcp_client's rule).
                level = plugin_contacts.level(manifest, tool.name)
                hazardous = level == plugin_contacts.LEVELS[-1]
                permissions.set_dynamic_approval_default(
                    name, not _covered(auto, tool.name, level))
                registry.register(ToolSpec(
                    name=name,
                    schema=schema_for(record, tool),
                    handler=handler,
                    available_check=available,
                    approval_notice=_notice(record.name),
                    # MCP's two declarations, for MCP's reasons: the tool's
                    # own description is the whole of what a grant can be
                    # informed by, and the call has its own clock.
                    # PN55: a hazardous call is asked about each time, so
                    # nothing may answer for it ahead of the call, and a
                    # run with nobody to ask does not make one.
                    approval_check=_always if hazardous else None,
                    grant_policy=(GRANT_NEVER if hazardous
                                  else GRANT_ANYWHERE),
                    budget=BUDGET_IO,
                ))
                _registered.setdefault(record.name, {})[name] = (tool.name,
                                                                 level)
                names.append(name)
            if auto:
                logger.warning("Plugin %s is auto-approved; its tools will "
                               "not ask before running, but for any that is "
                               "hazardous, new or changed level.", record.id)
    return names


def unregister_all(registry) -> None:
    with _lock:
        for plugin in list(_registered):
            for name in _registered.pop(plugin, {}):
                registry.unregister(name)
                permissions.clear_dynamic_approval_defaults(name)


def refresh(registry=None, project_path: Optional[str] = None) -> list:
    """After `/plugin` installed, removed, replaced or toggled one: the
    tools again, and no runner left on code that is gone (PN9)."""
    if registry is None:
        from tools.registry import registry
    if project_path is None:
        from core import config_loader
        project_path = config_loader.get_project_path()
    with _lock:
        unregister_all(registry)
        stop_all()
        return register_all(registry, project_path)


def set_auto_approve(record, manifest, on: bool) -> None:
    """`/plugin approval`, at once for tools already registered."""
    covered = auto_scope(manifest)[0] if on else {}
    plugin_store.set_auto_approved(record.name, record.id, on, tools=covered,
                                   origin=plugin_store.origin(record))
    with _lock:
        for name, (tool, level) in _registered.get(record.name, {}).items():
            permissions.set_dynamic_approval_default(
                name, not _covered(covered, tool, level))


def registered(plugin_name: str) -> list:
    with _lock:
        return list(_registered.get(plugin_name, []))


# ---- the grant (PN21, PN54) ------------------------------------------------

_LEVELS = ("none", "read", "write")

NO_GRANT = {"workspace": "none", "network": False, "hosts": [],
            "credentials": [], "private": []}


def _effective(workspace: str, hosts, credentials, private=()) -> dict:
    """A grant as a runner takes it. `network` is whether it reaches
    anything; `private` is the hosts that may lead into your own network
    because you were shown that they do (PN63)."""
    hosts = sorted(hosts)
    return {"workspace": workspace, "network": bool(hosts), "hosts": hosts,
            "credentials": sorted(credentials) if hosts else [],
            "private": sorted(set(private) & set(hosts))}


def declared_grant(manifest, settings: dict) -> dict:
    """Everything the plugin asks for, with your settings."""
    return _effective(
        manifest.access.workspace,
        plugin_contacts.hosts(manifest.contacts, settings),
        [c.name for c in plugin_contacts.credentials(manifest.contacts)])


def capped(granted: dict, declared: dict) -> dict:
    """A stored grant, never past what is declared now. ALL ITS HOSTS OR NO
    NETWORK (PN54, and the owner again on 2026-12-26 for PN64): one question,
    and no plugin runs with some of its tools failing."""
    workspace = min(granted["workspace"], declared["workspace"],
                    key=_LEVELS.index)
    allowed = set(declared["hosts"]) <= set(granted["hosts"])
    return _effective(workspace, declared["hosts"] if allowed else (),
                      set(declared["credentials"]) & set(
                          granted["credentials"]), granted["private"])


def narrowed(grant: dict, contacts, settings: dict) -> dict:
    """`grant` with only what `contacts` reach and sign in with."""
    return _effective(
        grant["workspace"],
        set(grant["hosts"]) & set(plugin_contacts.hosts(contacts, settings)),
        set(grant["credentials"]) & {
            c.name for c in plugin_contacts.credentials(contacts)},
        grant["private"])


def unasked(granted: dict, declared: dict) -> list:
    """The declared hosts and credentials nobody has answered about: an
    update added them, or a setting changed the host."""
    return sorted((set(declared["hosts"]) | set(declared["credentials"]))
                  - set(granted["asked"]))


def _grant(record, manifest, project: Optional[str], channel,
           settings: dict) -> dict:
    """What this plugin's tools may touch in `project`, asking the first
    time and again when it wants a host or a key nobody answered about. With
    nobody to ask -- a headless run -- the tool runs with what was granted
    and no network, and nothing is stored, so the question waits for a
    person."""
    declared = declared_grant(manifest, settings)
    if declared["workspace"] == "none" and not declared["hosts"]:
        return dict(NO_GRANT)
    orig = plugin_store.origin(record)
    stored = (plugin_store.grant(project, record.id, origin=orig)
              if project else None)
    new = unasked(stored, declared) if stored is not None else []
    # PN63: refused since it leads into your own network now. With nobody to
    # ask it stays refused, and what else was granted stays granted.
    moved = sorted(plugin_network.moved(record.name)
                   & set(capped(stored, declared)["hosts"])) if stored else []
    if stored is not None and not new and (
            not moved or channel is None or not project):
        return capped(stored, declared)
    before = capped({**stored, "hosts": []}, declared) if stored else NO_GRANT
    if channel is None or not project:
        return dict(before)
    first = stored is None
    if first:
        opening = (f"{record.id} is about to run one of its tools in this "
                   f"project for the first time, and asks for "
                   f"{access_phrase(declared['workspace'], declared['hosts'])}"
                   f".")
        refused = "Don't allow runs it with no workspace and no network."
        asked = declared
    else:
        opening = " ".join([
            *([f"{record.id} now also asks for {', '.join(new)}, which this "
               f"project has not been asked about."] if new else []),
            *([f"{', '.join(moved)} leads into your own network now, which "
               f"it did not when you allowed {record.id} to reach it."]
              if moved else [])])
        refused = ("Don't allow runs it with no network. Its workspace access "
                   "stays as it is.")
        asked = {**declared, "workspace": before["workspace"]}
    home = plugin_network.leads_home(declared["hosts"])
    lines = plugin_contacts.lines(manifest.contacts, settings, home)
    reach = ("What it contacts:\n" + "\n".join(f"  {x}" for x in lines)
             + f"\n\n{hosts_phrase()}\n\n") if lines else ""
    body = (f"{opening}\n\n{reach}"
            f"Project: {project}\nWorkspace: "
            f"{os.path.realpath(config.WORKSPACE_DIR)}\n\n"
            f"Its tools run {where_phrase()}.\n\n"
            f"Allow gives it what it asks for here. {refused} Either way "
            f"/plugin access {record.id} changes it later, and this is not "
            f"asked again in this project unless it asks for more.")
    yes = interaction.ask(channel, interaction.Request(
        kind=interaction.CONFIRM,
        payload={"title": f"What may {record.id} touch here?", "body": body,
                 "confirm_label": "Allow"}))
    granted = ({**asked, "private": sorted(home)} if yes is True
               else dict(before))
    plugin_network.asked_again(record.name)
    plugin_store.set_grant(
        project, record.id, granted["workspace"], hosts=granted["hosts"],
        credentials=granted["credentials"], private=granted["private"],
        asked=[*(stored["asked"] if stored else ()), *declared["hosts"],
               *declared["credentials"]], origin=orig)
    return _effective(granted["workspace"], granted["hosts"],
                      granted["credentials"], granted["private"])


def _secret_ask(channel):
    """The masked question a call may put to a person, or None."""
    if channel is None:
        return None
    return lambda title, body: interaction.ask(channel, interaction.Request(
        kind=interaction.SECRET, payload={"title": title, "body": body}))


def credentials_for(record, manifest, tools, grant: dict, channel) -> dict:
    """{name: value} of the keys `tools` may be handed under `grant`: those
    of the contacts that list one of them, and none without the network.
    plugin_credentials.Refused when a required one cannot be had."""
    if not grant["network"]:
        return {}
    wanted = [c for c in plugin_contacts.credentials(
        plugin_contacts.for_tools(manifest, tools))
        if c.name in grant["credentials"]]
    return plugin_credentials.collect(record, wanted, _secret_ask(channel))


# ---- the runner (PN24) ---------------------------------------------------

class RunnerError(Exception):
    """A call that did not get a result from the plugin's code."""


def open_network(record, contacts, settings: dict, grant: dict):
    """The network a runner or a server of this plugin runs in, started, or
    None: it was granted none, or nothing can hold it here and every prompt
    said so (PN65). plugin_network.NetworkError when it does not start, and
    then the plugin does not either: it never falls back to an open one."""
    if not grant["network"] or not holds_hosts():
        return None
    network = plugin_network.Network(record, contacts, settings,
                                     grant["hosts"], grant["private"])
    network.start(enclosed=isolation() == PROCESS)
    return network


class Runner:
    """One plugin's runner process for this session, for `tools`: all of its
    own, or those that share their contacts (PN57)."""

    def __init__(self, record, manifest, grant: dict, workspace: str,
                 tools=None, settings: Optional[dict] = None):
        self.tools = tuple(manifest.tools if tools is None else tools)
        self.settings = dict(settings or {})
        self.network = None
        self.record = record
        self.manifest = manifest
        self.grant = dict(grant)
        self.workspace = workspace
        self.isolation = isolation()
        self.key = _runner_key(record, grant, workspace)
        self.proc = None
        self.container = None
        self.tmp = None
        self._replies = queue.Queue()
        self._stderr = collections.deque(maxlen=200)
        self._stderr_reader = None
        self._next = 0
        self._call_lock = threading.Lock()

    # -- the command line --------------------------------------------------

    def _container_argv(self) -> list:
        record, grant = self.record, self.grant
        joined = self.network
        mounts = [(RUNNER, RUNNER_INSIDE, "ro"),
                  (record.root, PLUGIN_INSIDE, "ro")]
        if self.manifest.requirements:
            mounts.append((record.deps_root, DEPS_INSIDE, "ro"))
        self.container = f"venastine-plugin-{record.name}-{secrets.token_hex(4)}"
        if joined is not None:
            mounts += joined.mounts
        return sandbox._docker_argv(
            "", self.workspace, False, False,
            sandbox.known_runtime(), self.container,
            network_of=joined.container if joined is not None else "",
            workspace_access={"none": "none", "read": "ro",
                              "write": "rw"}[grant["workspace"]],
            mounts=tuple(mounts), keep_stdin=True,
            program=["python", "-I", "-S", "-B", RUNNER_INSIDE],
            labels=(f"venastine.plugin={record.name}",))

    def _init(self) -> dict:
        record, grant = self.record, self.grant
        inside = self.isolation == CONTAINER
        workspace = None
        if grant["workspace"] != "none":
            workspace = "/workspace" if inside else os.path.realpath(
                self.workspace)
        deps = None
        if self.manifest.requirements:
            deps = DEPS_INSIDE if inside else record.deps_root
        return {
            "type": "init", "protocol": 1,
            "tools": {t.name: t.module for t in self.tools},
            "plugin_dir": PLUGIN_INSIDE if inside else record.root,
            "deps_dir": deps, "workspace": workspace,
            "access": grant["workspace"], "network": grant["network"],
            "tmp_dir": "/tmp" if inside else self.tmp,  # nosec B108 - the container's own /tmp
            "idle_exit_s": IDLE_EXIT_S,
            "confine": ({"module": CONFINE}
                        if not inside and confined_here() else None),
        }

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        if self.isolation == CONTAINER:
            problem = container_problem()
            if problem:
                raise RunnerError(f"plugin tools run in a container, and "
                                  f"{problem}")
        try:
            self.network = open_network(
                self.record, plugin_contacts.for_tools(
                    self.manifest, [t.name for t in self.tools]),
                self.settings, self.grant)
        except plugin_network.NetworkError as exc:
            raise RunnerError(f"what holds it to its hosts did not start, so "
                              f"it does not run: {exc}") from exc
        if self.isolation == CONTAINER:
            os.makedirs(self.workspace, exist_ok=True)
            argv, cwd, env = self._container_argv(), None, None
        else:
            self.tmp = tempfile.mkdtemp(prefix=f"venastine-plugin-{self.record.name}-")
            if self.grant["workspace"] != "none":
                os.makedirs(self.workspace, exist_ok=True)
            argv = [sys.executable, "-I", "-S", "-B", RUNNER]
            if self.network is not None:
                argv = self.network.join(argv)
            cwd = (os.path.realpath(self.workspace)
                   if self.grant["workspace"] != "none" else self.tmp)
            env = sandbox._scrubbed_env()
            env.update({"TMPDIR": self.tmp, "TEMP": self.tmp, "TMP": self.tmp,
                        "PYTHONIOENCODING": "utf-8"})
        popen_extra = ({"start_new_session": True}
                       if self.isolation == PROCESS and os.name != "nt"
                       else {})
        try:
            self.proc = subprocess.Popen(  # nosec B603 - the harness's own runner, in the harness's own container argv or this interpreter; no shell
                argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, cwd=cwd, env=env, **popen_extra)
        except OSError as exc:
            self._cleanup()
            raise RunnerError(f"the runner did not start: {exc}") from exc
        threading.Thread(target=self._read_replies, daemon=True).start()
        self._stderr_reader = threading.Thread(
            target=self._read_stderr, args=(self.proc.stderr,), daemon=True)
        self._stderr_reader.start()
        self._send(self._init())
        reply = self._wait(config.SANDBOX_TIMEOUT_SECONDS, None)
        if reply.get("type") == "refused":
            self.stop()
            raise RunnerError(f"refused to run: {reply.get('reason')}")
        if reply.get("type") != "ready":
            self.stop()
            raise RunnerError("the runner did not say it was ready")

    def alive(self) -> bool:
        return (self.proc is not None and self.proc.poll() is None
                and (self.network is None or self.network.alive()))

    def stop(self) -> None:
        proc, self.proc = self.proc, None
        if proc is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass  # already gone; the wait below says so
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self._kill(proc)
        self._cleanup()

    def _kill(self, proc) -> None:
        if self.container:
            try:
                subprocess.run(  # nosec B603 - kills this runner's own container by the name it was given
                    [sandbox.known_runtime(), "kill", self.container],
                    capture_output=True, timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                pass  # the process kill below still runs
        if not self.container and os.name != "nt":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass  # already gone or no process group; proc.kill() follows
        proc.kill()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            logger.warning("Plugin %s's runner did not exit when killed.",
                           self.record.id)

    def _cleanup(self) -> None:
        # After the plugin's own container, which was in it.
        self._end_network()
        if self.tmp:
            shutil.rmtree(self.tmp, ignore_errors=True)
            self.tmp = None

    def _end_network(self) -> None:
        network, self.network = self.network, None
        if network is not None:
            network.stop()

    # -- the pipe ----------------------------------------------------------

    def _read_replies(self) -> None:
        stream = self.proc.stdout
        while True:
            line = stream.readline(MAX_REPLY_BYTES + 1)
            if not line:
                self._replies.put(None)
                # An idle runner exits by itself, and its network with it.
                self._end_network()
                return
            if len(line) > MAX_REPLY_BYTES or not line.endswith(b"\n"):
                self._replies.put({"type": "broken", "reason":
                                   "a reply longer than the protocol allows"})
                return
            try:
                self._replies.put(json.loads(line))
            except ValueError:
                self._replies.put({"type": "broken",
                                   "reason": "a reply that is not JSON"})
                return

    def _read_stderr(self, stream) -> None:
        for line in iter(lambda: stream.readline(4096), b""):
            self._stderr.append(line)

    def stderr_tail(self) -> str:
        """The end of what it printed. The output policy reads it whole,
        long lines rejoined, before it is cut: the policy matches only text
        it can see whole."""
        text = b"".join(self._stderr).decode("utf-8", "replace")
        return redact_output_text(text)[-MAX_STDERR_CHARS:]

    def _send(self, message: dict) -> None:
        try:
            self.proc.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
        except (OSError, ValueError) as exc:
            raise RunnerError(f"the runner stopped ({exc}); "
                              f"{self._exit_note()}") from exc

    def _exit_note(self) -> str:
        if self._stderr_reader is not None:
            self._stderr_reader.join(timeout=LAST_OUTPUT_WAIT_S)
        tail = self.stderr_tail().strip().splitlines()[-5:]
        return ("its last output: " + " | ".join(tail)) if tail else (
            "it printed nothing")

    def _wait(self, timeout: float, cancel) -> dict:
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                proc = self.proc
                self.proc = None
                if proc is not None:
                    self._kill(proc)
                self._cleanup()
                raise RunnerError(f"no answer within {timeout:.0f}s, so its "
                                  f"runner was stopped; the next call starts "
                                  f"a fresh one")
            if cancel is not None and cancel.cancelled():
                proc = self.proc
                self.proc = None
                if proc is not None:
                    self._kill(proc)
                self._cleanup()
                raise RunnerError("cancelled; its runner was stopped")
            try:
                reply = self._replies.get(timeout=min(left, 0.2))
            except queue.Empty:
                continue
            if reply is None:
                proc, self.proc = self.proc, None
                if proc is not None:
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        self._kill(proc)
                self._cleanup()
                raise RunnerError(f"the runner exited; {self._exit_note()}")
            if reply.get("type") == "broken":
                self.stop()
                raise RunnerError(f"the runner sent {reply['reason']}")
            return reply

    def call(self, tool: str, params: dict, settings: dict,
             cancel=None, credentials: Optional[dict] = None) -> dict:
        with self._call_lock:
            self._next += 1
            call_id = self._next
            network = self.network
            if network is not None:
                network.begin()
            self._send({"type": "call", "id": call_id, "tool": tool,
                        "params": params, "settings": settings,
                        "credentials": credentials or {}})
            while True:
                reply = self._wait(config.SANDBOX_TIMEOUT_SECONDS, cancel)
                if reply.get("type") == "result" and reply.get("id") == call_id:
                    if not reply.get("ok") and network is not None:
                        reply["network"] = network.note()
                    return reply

    def check(self) -> dict:
        """{tool: "" | why} -- whether each tool's module imports and
        defines `run`, asked of the running runner (PN35)."""
        with self._call_lock:
            self._send({"type": "check"})
            while True:
                reply = self._wait(config.SANDBOX_TIMEOUT_SECONDS, None)
                if reply.get("type") == "checked":
                    return {str(k): str(v) for k, v in
                            (reply.get("tools") or {}).items()}


_runners: dict = {}       # (plugin name, its tools' contacts) -> Runner


def _mcp():
    """core.plugin_mcp when something imported it, else None: with no
    module loaded no server can be running, and stopping nothing should
    not import the MCP SDK."""
    return sys.modules.get("core.plugin_mcp")


def stop_all() -> None:
    """Every runner and every MCP server (PN26, PN30)."""
    with _lock:
        runners = list(_runners.values())
        _runners.clear()
    for runner in runners:
        try:
            runner.stop()
        except Exception:  # noqa: BLE001 -- on the way out
            logger.debug("Could not stop a plugin runner", exc_info=True)
    mcp = _mcp()
    if mcp is not None:
        mcp.stop_all()


def stop(plugin_name: str) -> None:
    """One plugin's runner and servers, before its files or grant change."""
    with _lock:
        runners = [_runners.pop(slot) for slot in list(_runners)
                   if slot[0] == plugin_name]
    for runner in runners:
        runner.stop()
    mcp = _mcp()
    if mcp is not None:
        mcp.stop(plugin_name)


# ---- dependencies (PN22) -------------------------------------------------

class BuildError(Exception):
    """A dependency build that did not finish; nothing was installed."""


def host_python_tag() -> str:
    """What a host build's wheels were chosen for: the interpreter's cache
    tag and the platform, so a venv from another Python is not reused."""
    return f"{sys.implementation.cache_tag}-{sysconfig.get_platform()}"


def _image_id() -> str:
    return sandbox._resolved_image_id(config.SANDBOX_DOCKER_IMAGE,
                                      sandbox.known_runtime())


def deps_problem(record, manifest) -> Optional[str]:
    """Why this plugin's built dependencies cannot be used here, or None.
    Built for another isolation, image or Python, or changed since: each
    one is a reinstall, which builds them again."""
    if not manifest.requirements:
        return None
    built = record.deps
    if not built:
        return "its dependencies were never built"
    if built.get("isolation") != isolation():
        return (f"its dependencies were built for "
                f"plugin_tool_isolation: {built.get('isolation')}, and it is "
                f"now {isolation()}")
    if isolation() == CONTAINER:
        image = _image_id()
        if image and built.get("image") and image != built["image"]:
            return ("its dependencies were built in another image than "
                    "sandbox_image is now")
    elif built.get("python") != host_python_tag():
        return (f"its dependencies were built for {built.get('python')}, and "
                f"this harness runs {host_python_tag()}")
    if plugin_store.digest(record.deps_root) != built.get("digest"):
        return "its dependencies changed on disk since they were built"
    return None


def build_deps(name: str, manifest, staging: str, out) -> tuple:
    """(deps folder, what to record) for a plugin with requirements, built
    after the yes and before anything is committed. BuildError otherwise,
    with nothing left behind."""
    requirements = os.path.join(staging, plugin_format.REQUIREMENTS)
    target = plugin_store.new_deps_dir()
    count = len(manifest.requirements)
    try:
        if isolation() == CONTAINER:
            problem = container_problem()
            if problem:
                raise BuildError(f"its dependencies are built in the sandbox "
                                 f"image, and {problem}")
            out(f"Installing {count} locked package"
                f"{'' if count == 1 else 's'} into {config.SANDBOX_DOCKER_IMAGE}"
                f", wheels only, every hash checked...")
            runtime = sandbox.known_runtime()
            user = None
            if runtime == sandbox.DOCKER and hasattr(os, "getuid"):
                # A rootful Docker writes as root into the bind mount, and a
                # root-owned folder in your store is one uninstall cannot
                # remove. Rootless Podman already maps root to you.
                user = f"{os.getuid()}:{os.getgid()}"
            argv = sandbox._docker_argv(
                "", config.WORKSPACE_DIR, True, False, runtime,
                f"venastine-plugin-build-{name}-{secrets.token_hex(4)}",
                workspace_access="none",
                mounts=((target, DEPS_INSIDE, "rw"),
                        (requirements, REQUIREMENTS_INSIDE, "ro")),
                program=["python", "-m", "pip", "install", *PIP_FLAGS,
                         "--target", DEPS_INSIDE, "-r", REQUIREMENTS_INSIDE],
                labels=(f"venastine.plugin={name}",),
                env=("HOME=/tmp",), user=user)
            built = {"isolation": CONTAINER}
        else:
            out(f"Installing {count} locked package"
                f"{'' if count == 1 else 's'} for this computer's Python, "
                f"wheels only, every hash checked...")
            argv = [sys.executable, "-m", "pip", "install", *PIP_FLAGS,
                    "--target", target, "-r", requirements]
            built = {"isolation": PROCESS, "python": host_python_tag()}
        try:
            done = subprocess.run(  # nosec B603 - pip, from this interpreter or the sandbox image, over a hash-locked requirements file; no shell
                argv, capture_output=True, text=True,
                timeout=BUILD_TIMEOUT_S, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise BuildError(f"pip did not finish within {BUILD_TIMEOUT_S}s") \
                from None
        except OSError as exc:
            raise BuildError(f"pip did not start: {exc}") from exc
        if done.returncode != 0:
            tail = ((done.stderr or "") + (done.stdout or "")).strip()
            raise BuildError("pip refused the lock:\n" + "\n".join(
                tail.splitlines()[-15:]))
        if isolation() == CONTAINER:
            built["image"] = _image_id()
        built["digest"] = plugin_store.digest(target)
        built["packages"] = count
        return target, built
    except BaseException:
        plugin_store.discard(target)
        raise


# ---- a call --------------------------------------------------------------

def _manifest(record):
    return plugin_format.read_installed(record.root, record.name)


def _runner_key(record, grant: dict, workspace: str) -> tuple:
    """What a runner was started with; a change to any of it is another."""
    return (isolation(), grant["workspace"], tuple(grant["hosts"]),
            tuple(grant["private"]), workspace, record.installed_at)


def group(manifest, tool: str) -> tuple:
    """The names of the contacts `tool` uses. Tools with the same ones share
    a runner, so a tool that contacts nothing has no network to misuse, and
    what the trust modal says of each tool is held to by its container
    (PN57, the owner's choice)."""
    return tuple(c.name for c in plugin_contacts.for_tools(manifest, [tool]))


def groups(manifest) -> dict:
    """{contacts: [tool, ...]} for the plugin's own tools, one runner each."""
    out = {}
    for tool in manifest.tools:
        out.setdefault(group(manifest, tool.name), []).append(tool)
    return out


def _runner(record, manifest, tool: str, grant: dict,
            settings: dict) -> Runner:
    workspace = config.WORKSPACE_DIR
    contacts = plugin_contacts.for_tools(manifest, [tool])
    grant = narrowed(grant, contacts, settings)
    shared = group(manifest, tool)
    slot = (record.name, shared)
    key = _runner_key(record, grant, workspace)
    with _lock:
        runner = _runners.get(slot)
        if runner is not None and (runner.key != key or not runner.alive()):
            _runners.pop(slot, None)
            runner.stop()
            runner = None
        if runner is None:
            # At START, not per call: it hashes the whole build and asks
            # the runtime for the image's id, and a running runner already
            # holds what was checked.
            problem = deps_problem(record, manifest)
            if problem:
                raise RunnerError(f"it cannot run: {problem}. "
                                  f"{reinstall_command(record)} builds them "
                                  f"again")
            runner = Runner(record, manifest, grant, workspace,
                            groups(manifest)[shared], settings)
            runner.start()
            _runners[slot] = runner
        return runner


def run_tool(plugin_name: str, tool: str, params: dict, *,
             response_channel=None, cancel=None) -> dict:
    """One call of a plugin's tool, start to finish. Never raises for
    anything the plugin or the machine can cause: the reason is the
    result."""
    record = plugin_store.installed().get(plugin_name)
    if record is None or not plugin_store.enabled():
        return {"error": f"the plugin {plugin_name} is not installed or "
                         f"plugins are off"}
    off = disabled_here(record)
    if off:
        stop(plugin_name)
        return {"error": off}
    different = plugin_store.changes(record)
    if different:
        return {"error": f"{record.id}'s files changed since it was "
                         f"installed ({'; '.join(different[:3])}); install it "
                         f"again to use its tools"}
    try:
        manifest = _manifest(record)
    except (OSError, UnicodeDecodeError, PluginFormatError) as exc:
        return {"error": f"{record.id}'s manifest cannot be read: {exc}"}
    if manifest.tool(tool) is None:
        return {"error": f"{record.id} has no tool {tool}"}
    from core import config_loader
    project = config_loader.get_project_path()
    try:
        settings, _ = plugin_store.effective_settings(plugin_name, manifest)
        grant = _grant(record, manifest, project, response_channel, settings)
        credentials = credentials_for(record, manifest, [tool], grant,
                                      response_channel)
        runner = _runner(record, manifest, tool, grant, settings)
        reply = runner.call(tool, params, settings, cancel, credentials)
    except (RunnerError, plugin_credentials.Refused) as exc:
        return {"error": f"{record.id}: {exc}"}
    except Exception as exc:  # noqa: BLE001 -- the machine's failure is the call's result
        logger.exception("Plugin tool %s__%s failed outside its code",
                         plugin_name, tool)
        return {"error": f"{record.id}: the harness could not run it "
                         f"({type(exc).__name__}: {exc})"}
    name = plugin_format.tool_name(plugin_name, tool)
    if reply.get("ok"):
        result = reply.get("result")
        return plugin_result.bounded(
            result if isinstance(result, dict) else {"result": result}, name)
    error = {"error": f"{record.id}'s tool {tool} failed: "
                      f"{_said(reply.get('error', 'no reason given'))}"}
    if reply.get("network"):
        # The harness's words, not the plugin's: a library says "connection
        # reset" of a host that was refused.
        error["network"] = reply["network"]
    if isinstance(reply.get("trace"), list):
        # Its last line is the error again, as long as the error was.
        error["trace"] = [_said(line) for line in reply["trace"]]
    return plugin_result.bounded(error, name)


def _said(text) -> str:
    """One piece of a failed call's own words: through the output policy,
    then cut."""
    return redact_output_text(str(text))[:MAX_ERROR_CHARS]


def _handler(plugin_name: str, tool: str):
    def handler(params: dict, response_channel=None, cancel=None) -> dict:
        return run_tool(plugin_name, tool, params,
                        response_channel=response_channel, cancel=cancel)
    return handler


# ---- the shells' two hooks -----------------------------------------------

def setup(project_path: Optional[str]) -> list:
    """At startup, after the loader: every installed plugin's tools."""
    from tools.registry import registry
    try:
        names = register_all(registry, project_path)
    except Exception:  # noqa: BLE001 -- a plugin must never stop startup
        logger.exception("Plugin tools could not be registered")
        return []
    if names:
        logger.info("Registered %d plugin tool(s).", len(names))
    return names


def teardown() -> None:
    """On the way out: every runner this process started."""
    stop_all()


def reset() -> None:
    """No runner left and no tool registered: tests/conftest.py's reset of
    this module's two process-lifetime tables, through the functions that
    keep the registry and the approval defaults in step with them."""
    stop_all()
    from tools.registry import registry
    unregister_all(registry)
