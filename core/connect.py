"""`/connect`'s catalogue, its sign-in flows, and the one way a key is stored
(ROADMAP_v3 §79, HD5, HD13).

Connecting a model used to mean copying `providers.json.example` and editing
JSON by hand -- the one setup step README said nothing could do for you. This
module is everything about it that is not drawing: which providers there are,
the OAuth flows whose providers explicitly invite a third-party app to use
them, and where a key ends up. The TUI owns the asking.

ONLY FOUR PROVIDERS SIGN IN, AND THAT IS A RULING RATHER THAN A GAP. The
owner asked for OAuth only where the provider's official guidance gives a
third-party app explicit permission:

  * Hugging Face, https://huggingface.co/docs/hub/oauth -- a "Sign in with HF"
    flow "in any website or App", the `inference-api` scope ("Make inference
    requests to Inference Providers on behalf of the user"), public apps with
    no secret, and a device code flow for apps with no browser of their own.
  * OpenRouter, https://openrouter.ai/docs/guides/overview/auth/oauth -- "Use
    OAuth to let your users bring their own OpenRouter API key to your app",
    PKCE, and a mode with no callback URL in which the code is shown to the
    user to copy.
  * ModelScope, whose app registration (modelscope.ai, Access Control, OAuth
    Connected App) says "Users can authorize your application through
    ModelScope OAuth to obtain ModelScope-related permissions associated with
    the user" and offers the scope `api-inference` ("Invoke API Inference").
    modelscope.cn's form says the same in its original Chinese and offers the
    same scope (read 2026-10-26); it is a separate site with separate
    accounts, so it is a sign-in of its own (batch 176).
  * OpenAI's Sign in with ChatGPT, https://developers.openai.com/siwc -- a
    Plus or Pro subscriber spends their ChatGPT plan inside open-source and
    locally hosted apps, with no client secret (ROADMAP_v3 §83). A remotely
    hosted app needs OpenAI's interest form first, so this one is LOCAL
    ONLY (CG1), and its credential lives in `core/chatgpt_auth.py`: an
    access token that expires hourly and a refresh token, not a key.

Hugging Face's and OpenRouter's flows need no server of ours to receive a
redirect, which is why both work the same in a local terminal and in a
browser tab. ModelScope's does not work that way: its token endpoint takes
only a confidential client (`client_secret_basic` / `client_secret_post` in
its discovery document, read 2026-10-22, and the same on modelscope.cn), so
only a hosted bridge, which can keep the secret, completes it --
`deploy/hosted/sign_in.py` -- and a local install connects either ModelScope
site with a pasted key. ChatGPT's redirect comes back to a listener on
127.0.0.1, which only the person's own machine can reach. Everything else
is a pasted key everywhere.

NO HTTP LIBRARY IS IMPORTED AT MODULE SCOPE. Every network call goes through a
`post` callable the caller may replace, and the default imports `httpx` when
it runs: the suite's root `conftest.py` stubs `httpx` for the whole process,
so the flows are tested against fake transports rather than a fake library.
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlencode, urlsplit

import credentials
import provider_store

HF_DEVICE_URL = "https://huggingface.co/oauth/device"
HF_TOKEN_URL = "https://huggingface.co/oauth/token"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"

OPENROUTER_AUTH_URL = "https://openrouter.ai/auth"
OPENROUTER_KEYS_URL = "https://openrouter.ai/api/v1/auth/keys"
OPENROUTER_KEY_LABEL = "Venastine Research Harness"

# How long one sign-in request may take before it is reported as unreachable.
# A device-code poll is many short requests, so this bounds each one and the
# code's own `expires_in` bounds the whole wait.
_HTTP_TIMEOUT_S = 30

Post = Callable[[str, dict], tuple[int, dict]]


class ConnectError(Exception):
    """A sign-in or a key that did not work, worded for the person at the
    keyboard. Never carries a credential: every message here is built from
    the provider's error CODE, not from anything the provider echoed."""


class ConnectCancelled(ConnectError):
    """The wait for a sign-in was stopped from our side (the app is closing)."""


@dataclass(frozen=True)
class Preset:
    """One provider `/connect` knows how to set up.

    `name` is what is typed; `provider` is the `providers.json` entry it
    writes, upper-case because `/model` upper-cases what it is given.
    `default_model` is switched to after connecting when it is set, and left
    alone when it is not -- a guessed model name is a 404 on the first turn.
    `sign_in` names the OAuth flow, or None where only a pasted key works;
    the two ModelScope sites' are completed by a hosted bridge, so each is
    offered only where the session's bridge says it can (security/hosted.py).
    """

    name: str
    provider: str
    label: str
    api_url: str
    is_v1_compatible: bool
    supports_stream_usage: bool
    default_model: Optional[str] = None
    sign_in: Optional[str] = None
    key_url: str = ""


# URLs and both flags match `providers.json.example` wherever the two name the
# same provider, so a key connected here behaves exactly like one typed there.
PRESETS: dict[str, Preset] = {p.name: p for p in (
    Preset("huggingface", "HUGGINGFACE", "Hugging Face Inference Providers",
           "https://router.huggingface.co/v1", True, False,
           default_model="openai/gpt-oss-120b", sign_in="huggingface",
           key_url="https://huggingface.co/settings/tokens"),
    # The default is free and served by its own maker. Chosen by the owner
    # in batch 168 after a survey on 2026-10-22: every free model listed
    # had ONE endpoint, and the previous default's (Nvidia's, for
    # nemotron-3-super-120b-a12b:free) had answered 404 for a day at 0%
    # uptime, while this one answered a plain call and a tool call.
    Preset("openrouter", "OPENROUTER", "OpenRouter",
           "https://openrouter.ai/api/v1", True, False,
           default_model="minimax/minimax-m3.1-flash:free",
           sign_in="openrouter", key_url="https://openrouter.ai/keys"),
    # Reports streaming usage, measured 2026-10-22 on four models
    # (DeepSeek-V4-Pro-0813, Qwen3.5-27B, Qwen3.8-27B, Nex-N2.5-mini): with
    # `stream_options` every one sent real counts, the last in a chunk with
    # no choices; without it three of the four sent all-zero usage, so the
    # meter could never show. modelscope.cn's endpoint was not measured.
    Preset("modelscope", "MODELSCOPE", "ModelScope API-Inference (modelscope.ai)",
           "https://api-inference.modelscope.ai/v1", True, True,
           sign_in="modelscope",
           key_url="https://www.modelscope.ai/my/myaccesstoken"),
    Preset("modelscope-cn", "MODELSCOPE_CN",
           "ModelScope API-Inference (modelscope.cn)",
           "https://api-inference.modelscope.cn/v1", True, False,
           sign_in="modelscope-cn",
           key_url="https://modelscope.cn/my/myaccesstoken"),
    # ROADMAP_v3 §83. Not v1-compatible: the plan takes the Responses API
    # only (Chat Completions answered 401, slice 0), which `core/client.py`
    # routes CHATGPT to by name. Its `providers.json` entry holds no key and
    # is written when a sign-in completes (CG20, `store_chatgpt_entry`).
    Preset("chatgpt", "CHATGPT", "ChatGPT plan (Sign in with ChatGPT)",
           "https://api.openai.com/v1", False, True, sign_in="chatgpt"),
    Preset("openai", "OPENAI", "OpenAI", "https://api.openai.com/v1",
           True, True, key_url="https://platform.openai.com/api-keys"),
    Preset("anthropic", "ANTHROPIC", "Anthropic", "", False, True,
           key_url="https://console.anthropic.com/settings/keys"),
    Preset("google", "GOOGLE", "Google Gemini", "", False, False,
           key_url="https://aistudio.google.com/apikey"),
    Preset("deepseek", "DEEPSEEK", "DeepSeek", "https://api.deepseek.com/v1",
           True, False),
    Preset("groq", "GROQ", "Groq", "https://api.groq.com/openai/v1",
           True, False),
    Preset("mistral", "MISTRAL", "Mistral", "https://api.mistral.ai/v1",
           True, False),
)}

# The names `core/client.py` routes by NAME rather than by the
# `is_v1_compatible` flag. A custom endpoint under one would be sent to a
# native SDK it is not -- or, for CHATGPT, to the plan's sign-in (§83) --
# so `custom` refuses them. Public since ROADMAP_v3 §125: /providers asks it
# which entries have no URL or reasoning flag to offer.
NATIVE_PROVIDERS = frozenset({"ANTHROPIC", "GOOGLE", "CHATGPT"})
_PROVIDER_NAME = re.compile(r"^[A-Z0-9][A-Z0-9_.-]{0,39}$")
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def custom_preset(name: str, url: str) -> Preset:
    """A preset for any OpenAI-compatible endpoint, named by the user.

    https only, except a loopback host, because the key travels in the
    Authorization header of every request and a local server is the one
    place plain http is ordinary.
    """
    provider = name.strip().upper()
    if not _PROVIDER_NAME.match(provider):
        raise ConnectError(
            f"{name!r} is not a usable provider name: letters, digits, "
            f"'_', '.' and '-', starting with a letter or digit.")
    if provider in NATIVE_PROVIDERS:
        raise ConnectError(
            f"{provider} is reserved for its own SDK; use /connect "
            f"{provider.lower()} instead.")
    check_endpoint_url(url)
    return Preset(provider.lower(), provider, f"{provider} (custom)",
                  url.strip(), True, False)


def check_endpoint_url(url: str) -> None:
    """Refuse a base URL a key should not be sent to, or return.

    Moved out of `custom_preset` for ROADMAP_v3 §125, where /providers edits
    an existing entry's URL by the same rule it was added under.
    """
    parts = urlsplit(url.strip())
    local = parts.hostname in _LOOPBACK_HOSTS
    if not parts.hostname or parts.scheme not in ("https", "http") or (
            parts.scheme == "http" and not local):
        raise ConnectError(
            f"{url!r} is not an https URL (plain http is accepted only for "
            f"localhost).")


def clean_key(raw: str) -> str:
    """The pasted key as it will be stored, or ConnectError.

    Surrounding whitespace is what a paste brings with it and is dropped;
    whitespace INSIDE is not a key at all, and storing it would turn every
    request into a 401 a long way from the paste that caused it.
    """
    key = (raw or "").strip()
    if not key:
        raise ConnectError("Nothing was entered.")
    if any(ch.isspace() for ch in key):
        raise ConnectError("That has spaces or line breaks inside it, so it "
                           "is not a key. Paste the key on its own.")
    return key


def entry_for(preset: Preset, key: str) -> dict:
    return {
        "API_URL": preset.api_url,
        "API_KEY": key,
        "is_v1_compatible": preset.is_v1_compatible,
        "supports_stream_usage": preset.supports_stream_usage,
    }


def store(preset: Preset, key: str, *, persist: bool) -> None:
    """Record `key` for `preset.provider`, then forget the cached client.

    `persist=False` is the shared hosted demo's rule (HD5): the key lives in
    this process's memory and nowhere else. `persist=True` writes
    `providers.json` through `save_credentials`, which keeps the file 0600
    and atomic and leaves any other field on an existing entry --
    `echoes_reasoning` included -- exactly as it was.
    """
    from core.client import forget_client

    if persist:
        credentials.save_credentials(
            preset.provider, key, preset.api_url,
            preset.is_v1_compatible, preset.supports_stream_usage)
    else:
        credentials.set_session_provider(preset.provider, entry_for(preset, key))
    forget_client(preset.provider)


def store_chatgpt_entry() -> None:
    """CHATGPT's `providers.json` entry, written when a sign-in completes
    (ROADMAP_v3 §83, CG20).

    It holds NO KEY -- the plan's tokens live in `chatgpt_auth.json` (CG4)
    -- and exists so that `/model`, the launch restore and the per-provider
    flags read CHATGPT the way they read every other entry. Written through
    `save_credentials`, so a field already on the entry (`accepts_images`,
    once a measurement sets it, CG7) stays as it was. Local installs only:
    the sign-in that calls this refuses on a hosted deployment (CG1).
    """
    from core.client import forget_client

    preset = PRESETS["chatgpt"]
    credentials.save_credentials(
        preset.provider, "", preset.api_url, preset.is_v1_compatible,
        preset.supports_stream_usage)
    forget_client(preset.provider)


def connected_providers() -> set:
    """Names that have a non-empty key right now, file and session alike,
    and CHATGPT while its sign-in holds a refresh token (§83): the plan has
    no key, so its token file is what says it is connected."""
    from core import chatgpt_auth

    names = {name for name, entry in credentials.load_provider_data().items()
             if entry.get("API_KEY")}
    if chatgpt_auth.status().signed_in:
        names.add("CHATGPT")
    return names


# ---------------------------------------------------------------------------
# ---- /model ----------------------------------------------------------------
# ---------------------------------------------------------------------------
# What `/model` may switch to, for either shell (ROADMAP_v3 §89). Moved out
# of the TUI's handler when the CLI got one: which switches REFUSE is the
# part two copies would come to disagree about, and a refusal one shell
# makes and the other skips is a turn that fails a long way from its cause.

MODEL_USAGE = "Usage: /model <name>, or /model <PROVIDER> <name>."


def _chatgpt_signed_out(command: str) -> str:
    return ("The ChatGPT plan is not signed in, so it cannot answer. /connect "
            f"chatgpt signs in; then /{command} CHATGPT <name>.")


CHATGPT_SIGNED_OUT = _chatgpt_signed_out("model")


def configured_providers(providers: dict) -> str:
    """The providers a switch can reach, for a bare `/model`."""
    from core import chatgpt_auth

    named = sorted(p for p, e in providers.items() if e.get("API_KEY"))
    # §83: the plan has no key; its sign-in is what connects it.
    if chatgpt_auth.status().signed_in:
        named.append("CHATGPT (signed in)")
    if named:
        return ", ".join(named)
    # Batch 329: the store is not edited by hand, so it names the commands
    # that write it, as `credentials.empty_key_refusal` does; a named file is.
    if credentials.using_store():
        return "none (add a key with /providers or /connect in the TUI)"
    return (f"none (add a key to {credentials.location()}, or with /connect "
            f"in the TUI)")


def model_switch(args: str, current_provider: str,
                 command: str = "model") -> tuple:
    """`(provider, model, providers, error)` for `/model`'s argument.

    `/model <name>` keeps `current_provider`; `/model <PROVIDER> <name>`
    switches both. `error` is the sentence a refusal shows, and the other
    three are None with it. `providers` is the file as read after any
    entry this wrote, for the caller's missing-key warning.

    `command` is `submodel` for `/submodel` (ROADMAP_v3 §57), which takes
    the same pairs and refuses the same ones: a subagent's turn is a chat
    turn on another pair, so the plan's refusals hold for it exactly. Only
    the sentences that name a command change.
    """
    from core import chatgpt_auth
    from security import hosted

    usage = {"model": MODEL_USAGE, "submodel": SUBMODEL_USAGE,
             "fallback": FALLBACK_USAGE}[command]
    parts = args.split()
    if len(parts) == 1:
        provider, model = current_provider, parts[0]
    elif len(parts) == 2:
        provider, model = parts[0].upper(), parts[1]
    else:
        return None, None, None, usage

    # CG1: a hosted deployment never reaches the plan, signed in or not, so
    # the switch refuses with the reason -- not with "/connect chatgpt
    # signs in", which that deployment refuses in turn (batch 195).
    if provider == "CHATGPT" and hosted.is_hosted():
        return None, None, None, chatgpt_auth.LOCAL_ONLY
    # ROADMAP_v3 §83. CG11's refusal is lifted: the plan answers since slice
    # 2b. While it is signed out a switch would fail the next turn rather
    # than this command, so this refuses and says how to sign in (CG20).
    if provider == "CHATGPT" and not chatgpt_auth.status().signed_in:
        return None, None, None, _chatgpt_signed_out(command)
    providers = credentials.load_provider_data()
    if provider == "CHATGPT" and provider not in providers:
        # A sign-in made before slice 2b wrote no entry; it is written now.
        try:
            store_chatgpt_entry()
        except (OSError, ValueError, provider_store.StoreError) as exc:
            # StoreError since batch 329: a store this session could not
            # open (KS5) is the store route's way for this write to fail,
            # and it propagated out of /model instead of reaching this line.
            return (None, None, None,
                    f"Could not record CHATGPT in {credentials.location()}: "
                    f"{exc}")
        providers = credentials.load_provider_data()

    # Unknown provider REFUSES: api_initialization would raise the same
    # ValueError on the next turn, a long way from the typo that caused it.
    if provider not in providers:
        return (None, None, None,
                f"Unknown provider {provider!r}. Configured: "
                f"{', '.join(sorted(providers)) or 'none'}.")
    return provider, model, providers, None


def agent_pin_note(agent, provider: str, model: str) -> Optional[str]:
    """The note a switch owes when an active agent pins its own pair.

    An agent may name its own model/provider (§18), and those win for a
    chat turn. Without this the switch is a silent no-op for as long as
    that agent is active -- the failure shape this project keeps
    producing.
    """
    if agent is None or not agent.pins_model:
        return None
    return (f"Note: agent {agent.name!r} pins "
            f"{agent.provider or provider} | {agent.model or model} for "
            f"chat turns, so this applies to /research and to turns after "
            f"/agent default.")


# ---------------------------------------------------------------------------
# ---- /submodel (ROADMAP_v3 §57) ---------------------------------------------
# ---------------------------------------------------------------------------
# The model a spawned subagent runs on, for either shell (SM11). Everything
# the command SAYS is decided here and both shells only print it, for
# model_switch's reason above: two copies of what a command reports are two
# copies that come to disagree. The pair itself lives in
# core/pipeline_models.py as the `subagent` role, and the spawn reads it in
# agents/subagent_tool.py.

SUBMODEL_USAGE = ("Usage: /submodel <name>, or /submodel <PROVIDER> <name>, "
                  "or /submodel off.")

#: The runs `/submodel` never reaches, whatever it is set to (SM8). Said by
#: every report, because a choice whose reach is invisible is the silent
#: no-op SM3 exists to close.
SUBMODEL_UNREACHED = ("the compactor, the pipeline reviewer and /init's "
                      "initializer, which run on the session model")

#: What `off` is spelled as. `/critic off`'s spellings, so the three role
#: commands take the same words.
_OFF = ("off", "clear", "auto", "none")


def submodel_pinned_agents() -> list:
    """The spawnable agents `/submodel` does not reach: any that pins
    either half of its own pair (SM6). Sorted, for a stable sentence."""
    from agents.manager import manager

    return sorted(name for name, agent in manager.all().items()
                  if agent.spawnable is True and agent.pins_model)


def _submodel_reach() -> str:
    pinned = submodel_pinned_agents()
    agents = (f"the agents that pin their own model ({', '.join(pinned)}), "
              f"or " if pinned else "")
    return f"It does not reach {agents}{SUBMODEL_UNREACHED}."


def submodel_label() -> Optional[str]:
    """`PROVIDER | model` while a submodel is set, else None. What the TUI's
    header and either shell's opening lines show (SM10)."""
    from core import pipeline_models

    pair = pipeline_models.resolve("subagent")
    if pair is None:
        return None
    return f"{pair['provider_name']} | {pair['model']}"


def submodel_command(args: str, current_provider: str) -> list:
    """What `/submodel <args>` does and says: `[(kind, text)]`, where kind
    is "system" or "error", in the order to print them.

    THE STORE IS THE SETTING. There is no session copy for a spawn to read
    instead, so a write that failed changed nothing, and this says so
    rather than announcing a pair the next spawn will not use. The failure
    itself WARNED inside `pipeline_models._write`.

    A provider with no key WARNS and is kept (SM9), `/model`'s rule for
    `/model`'s reason: a local OpenAI-compatible endpoint takes none and
    the ChatGPT plan has none at all.
    """
    from core import pipeline_models

    text = args.strip()
    if not text:
        label = submodel_label()
        if label:
            lines = [("system", f"Subagents: {label} (remembered). A spawned "
                                f"agent that pins no model of its own runs "
                                f"on it.")]
        else:
            lines = [("system", "No submodel set: a spawned subagent runs on "
                                "the same model as the run that spawns it.")]
        return lines + [("system", _submodel_reach()),
                        ("system", SUBMODEL_USAGE)]

    if text.lower() in _OFF:
        outcome = pipeline_models.forget("subagent")
        if outcome == "failed":
            return [("error", "The remembered submodel could not be "
                              "cleared, so spawns still use it.")]
        if outcome == "absent":
            return [("system", "No submodel was set.")]
        return [("system", "Submodel cleared: a spawned subagent runs on the "
                           "same model as the run that spawns it again.")]

    provider, model, providers, error = model_switch(
        text, current_provider, command="submodel")
    if error:
        return [("error", error)]
    if not pipeline_models.remember("subagent", provider, model):
        return [("error", f"{provider} | {model} could not be saved, so "
                          f"spawns are unchanged.")]
    lines = [("system", f"Subagents will run on {provider} | {model} from "
                        f"the next spawn, in this launch and later ones, "
                        f"until /submodel off.")]
    missing = credentials.missing_credential_message(
        provider, providers[provider])
    if missing:
        lines.append(("error", missing))
    return lines + [("system", _submodel_reach())]


# ---------------------------------------------------------------------------
# ---- /fallback (ROADMAP_v4 §180) --------------------------------------------
# ---------------------------------------------------------------------------
# The second model, for either shell, on /submodel's terms: what the command
# says is decided here and both shells print it. The pair is the `fallback`
# role in core/pipeline_models.py, and core/second_model.py is what reads it.

FALLBACK_USAGE = ("Usage: /fallback <name>, or /fallback <PROVIDER> <name>, "
                  "or /fallback off.")

#: Said by every report of a pair that is set, because setting one decides
#: who else may read a conversation.
FALLBACK_SENDS = ("When a provider stops a reply for its content, the same "
                  "conversation is sent to it once, unchanged, and it "
                  "answers for the rest of that turn or research pass.")


def fallback_label() -> Optional[tuple]:
    """`("PROVIDER | model", where it is set)`, or None with none set."""
    from core import pipeline_models, second_model

    pair = pipeline_models.resolve(second_model.ROLE)
    if pair is None:
        return None
    return (second_model.label(pair["provider_name"], pair["model"]),
            "remembered" if pipeline_models.remembered(second_model.ROLE)
            else "config.yaml")


def fallback_line() -> Optional[str]:
    """The line either shell opens with while a second model is set, for
    SM10's reason: no flag of this launch names it."""
    found = fallback_label()
    if found is None:
        return None
    clears = ("/fallback off clears it" if found[1] == "remembered"
              else "/config fallback_model off clears it")
    return f"Second model: {found[0]} ({found[1]}; {clears})"


def fallback_command(args: str, current_provider: str,
                     current_model: str) -> list:
    """What `/fallback <args>` does and says, `submodel_command`'s shape."""
    from core import pipeline_models, second_model

    role, text = second_model.ROLE, args.strip()
    if not text:
        found = fallback_label()
        if found is None:
            return [("system", "No second model set: a reply its provider "
                               "stops for its content ends the turn, and "
                               "says why."),
                    ("system", FALLBACK_USAGE)]
        return [("system", f"Second model: {found[0]} ({found[1]})."),
                ("system", FALLBACK_SENDS), ("system", FALLBACK_USAGE)]

    if text.lower() in _OFF:
        outcome = pipeline_models.forget(role)
        if outcome == "failed":
            return [("error", "The remembered second model could not be "
                              "cleared, so it is still used.")]
        lines = [("system", "No second model was remembered."
                  if outcome == "absent" else "Second model cleared.")]
        left = fallback_label()
        if left:
            lines.append(("system", f"config.yaml still sets one: {left[0]}. "
                                    f"/config fallback_model off clears it."))
        return lines

    provider, model, providers, error = model_switch(
        text, current_provider, command="fallback")
    if error:
        return [("error", error)]
    if not pipeline_models.remember(role, provider, model):
        return [("error", f"{provider} | {model} could not be saved, so the "
                          f"second model is unchanged.")]
    lines = [("system", f"Second model set to {provider} | {model}, in this "
                        f"launch and later ones, until /fallback off."),
             ("system", FALLBACK_SENDS)]
    missing = credentials.missing_credential_message(
        provider, providers[provider])
    if missing:
        lines.append(("error", missing))
    if (provider, model) == (current_provider, current_model):
        lines.append(("error", "That is the model this session already runs "
                               "on, so there is no other to go on with."))
    return lines


# ---------------------------------------------------------------------------
# ---- HTTP -----------------------------------------------------------------
# ---------------------------------------------------------------------------

def _request(method: str, url: str, **kwargs) -> tuple[int, dict]:
    import httpx

    try:
        response = getattr(httpx, method)(url, timeout=_HTTP_TIMEOUT_S,
                                          **kwargs)
    except httpx.HTTPError as exc:
        raise ConnectError(
            f"Could not reach {urlsplit(url).hostname}: "
            f"{type(exc).__name__}.") from None
    try:
        body = response.json()
    except ValueError:
        body = {}
    return response.status_code, body if isinstance(body, dict) else {}


def post_form(url: str, data: dict) -> tuple[int, dict]:
    return _request("post", url, data=data)


def post_json(url: str, payload: dict) -> tuple[int, dict]:
    return _request("post", url, json=payload)


def get_json(url: str) -> tuple[int, dict]:
    """GET `url` and read a JSON object; `post_*`'s shape and refusals."""
    return _request("get", url)


# ---------------------------------------------------------------------------
# ---- Hugging Face: the device code flow ------------------------------------
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class DeviceCode:
    device_code: str
    user_code: str
    verification_uri: str
    verification_uri_complete: Optional[str]
    expires_in: int
    interval: int

    @property
    def open_url(self) -> str:
        """The page to send the person to: the one with the code already
        filled in when Hugging Face offers it."""
        return self.verification_uri_complete or self.verification_uri


def hf_device_start(client_id: str, *, post: Post = post_form) -> DeviceCode:
    """Ask Hugging Face for a device code.

    Only `client_id` is sent, exactly as Hugging Face's own sample does: the
    SCOPES belong to the OAuth app's registration (`openid profile
    inference-api`), so they cannot be widened from here.
    """
    if not client_id:
        raise ConnectError(
            "Hugging Face sign-in is not set up in this install "
            "(hf_oauth_client_id in config.yaml is empty). Paste a token "
            "instead: /connect huggingface --key")
    status, body = post(HF_DEVICE_URL, {"client_id": client_id})
    try:
        return DeviceCode(
            device_code=str(body["device_code"]),
            user_code=str(body["user_code"]),
            verification_uri=str(body["verification_uri"]),
            verification_uri_complete=(
                str(body["verification_uri_complete"])
                if body.get("verification_uri_complete") else None),
            expires_in=int(body.get("expires_in") or 900),
            interval=max(1, int(body.get("interval") or 5)),
        )
    except (KeyError, TypeError, ValueError):
        raise ConnectError(
            f"Hugging Face did not start a sign-in "
            f"({body.get('error') or f'HTTP {status}'}).") from None


def hf_device_poll(client_id: str, code: DeviceCode, *,
                   post: Post = post_form,
                   wait: Callable[[float], bool] | None = None,
                   now: Callable[[], float] = time.monotonic) -> str:
    """Wait for the person to approve the code; return the access token.

    `wait(seconds)` sleeps and answers True when the wait was STOPPED --
    `threading.Event.wait`'s contract -- which is how a closing app ends a
    poll that would otherwise keep the process alive until the code expired.
    The RFC 8628 answers are honoured: `authorization_pending` waits again,
    `slow_down` waits five seconds longer from then on, and `access_denied` /
    `expired_token` end it.
    """
    if wait is None:
        def wait(seconds: float) -> bool:
            time.sleep(seconds)
            return False

    deadline = now() + code.expires_in
    interval = code.interval
    while True:
        if wait(interval):
            raise ConnectCancelled("The sign-in was stopped.")
        if now() >= deadline:
            raise ConnectError("The code expired before it was approved. "
                               "Run /connect huggingface again.")
        status, body = post(HF_TOKEN_URL, {
            "grant_type": DEVICE_GRANT,
            "device_code": code.device_code,
            "client_id": client_id,
        })
        token = body.get("access_token")
        if status == 200 and isinstance(token, str) and token:
            return token
        error = body.get("error")
        if error == "authorization_pending":
            continue
        if error == "slow_down":
            interval += 5
            continue
        if error == "access_denied":
            raise ConnectError("The sign-in was declined on Hugging Face.")
        if error == "expired_token":
            raise ConnectError("The code expired before it was approved. "
                               "Run /connect huggingface again.")
        raise ConnectError(f"Hugging Face refused the sign-in "
                           f"({error or f'HTTP {status}'}).")


# ---------------------------------------------------------------------------
# ---- OpenRouter: PKCE with the code shown to copy -------------------------
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PkceStart:
    verifier: str
    url: str


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def openrouter_start(*, token: Callable[[int], str] = secrets.token_urlsafe
                     ) -> PkceStart:
    """The authorization URL, and the verifier that must accompany its code.

    NO `callback_url`, deliberately: OpenRouter then shows the code on its
    own page for the person to copy, which is what lets a terminal -- local
    or in a browser tab -- sign in with nothing listening for a redirect. A
    code challenge is REQUIRED in that mode, and S256 is the method
    OpenRouter recommends. 64 random bytes give an 86-character verifier,
    inside RFC 7636's 43-128.
    """
    verifier = token(64)
    query = urlencode({
        "code_challenge": _challenge(verifier),
        "code_challenge_method": "S256",
        "key_label": OPENROUTER_KEY_LABEL,
    })
    return PkceStart(verifier=verifier, url=f"{OPENROUTER_AUTH_URL}?{query}")


def openrouter_exchange(code: str, verifier: str, *,
                        post: Post = post_json) -> str:
    """Trade the copied code for the person's own OpenRouter key."""
    code = (code or "").strip()
    if not code:
        raise ConnectError("Nothing was entered.")
    status, body = post(OPENROUTER_KEYS_URL, {
        "code": code,
        "code_verifier": verifier,
        "code_challenge_method": "S256",
    })
    key = body.get("key")
    if status == 200 and isinstance(key, str) and key:
        return key
    raise ConnectError(
        f"OpenRouter did not accept that code (HTTP {status}). Codes are "
        f"single-use; run /connect openrouter again for a fresh one.")

