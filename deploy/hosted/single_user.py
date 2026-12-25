"""
deploy/hosted/single_user.py

ROADMAP_v3 §79 (HD7). Whether a private deployment may run as ONE person's
harness, with the full tool set -- and the one write that gives it that.

A VARIABLE ALONE WOULD FAIL OPEN, AND THIS IS WHY IT IS NOT ALONE. The
operator asks for single-user mode with `VENASTINE_SINGLE_USER`. Set on a
public Space by mistake, that would hand every visitor a shell next to the
operator's keys, so the request is honoured only while the app does not
answer an ANONYMOUS request: the bridge asks its own public URL for
`/healthz` with no credentials, and a reply carrying the bridge's own marker
means anyone can reach it, whatever the status. A private deployment answers
with an access denial (401, 403 or 404), never the marker: measured in batch
194, a private Space answers 404 and a private Studio 403. Anything that
cannot be decided -- no public URL, a network error, an error page, a
redirect or a 200 without the marker -- refuses, because "could not tell"
is not "private". In particular, a proxy's startup 503 must never unlock
the tools and leave a cached approval once the public app starts answering,
and neither may a redirect: Hugging Face answers plain http with a 301 to
https before it asks whether the Space is private, so an `http://`
`VENASTINE_PUBLIC_URL` draws one from a public Space as readily as from a
private one.

ONE LOCATION, WRITTEN ONCE. `config.yaml` is the only place a tool permission
lives (D24, and `config.py`'s docstring says why there is no override
variable). Single-user mode does not add one; at bridge start it writes the
file the same way `/config` does, through `config_edit`'s comment-preserving
writer, before any session imports `config`. A container restart puts the
shipped file back and the next start writes it again.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from typing import Optional
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

HEALTH_MARKER = "venastine-hosted"
CACHE_S = 60.0
# HD7. Only an access denial counts as a private response from the
# deployment's own public URL. Every other status is indeterminate, not
# evidence that anonymous access is denied -- a redirect included (batch
# 194): neither platform answers privacy with one, and Hugging Face sends
# its 301 to https before it checks.
#
# 404 IS HUGGING FACE'S ANSWER AND NOBODY ELSE'S. A private Space answers an
# anonymous visitor 404 (batch 194, measured), and so does any address that
# is simply wrong. So it counts only for the host the platform itself says
# this app is on (`SPACE_HOST`): there it cannot be a typing mistake.
_PRIVATE_STATUSES = frozenset({401, 403})

# What single-user mode turns on. Interactive sessions are not in it: they
# need Docker or Podman, which no Space has, and there is no fallback for
# them -- enabling the permission would only advertise a tool that always
# fails. shell_sessions, shell_output and shell_kill ship on since
# ROADMAP_v3 §100 (BG6) and stay listed, so this mode does not rest on a
# default that could change again; writing a value that is already set is
# a no-op (`unlock_config` writes only what differs).
UNLOCKED = (
    "tool_permissions.read",
    "tool_permissions.write",
    "tool_permissions.edit",
    "tool_permissions.shell",
    "tool_permissions.shell_background",
    "tool_permissions.shell_monitor",
    "tool_permissions.shell_input",
    "tool_permissions.shell_sessions",
    "tool_permissions.shell_output",
    "tool_permissions.shell_kill",
    # The verified bridge grants the host prerequisite in the file.
    # Hosted mode can only narrow it to omitted-backend fallback.
    "allow_host_backend",
    "allow_insecure_sandbox_fallback",
)


def requested(env=None) -> bool:
    env = os.environ if env is None else env
    return env.get("VENASTINE_SINGLE_USER", "").strip().lower() in (
        "1", "true", "yes", "on")


def public_url(env=None) -> Optional[str]:
    """Where an anonymous visitor would reach this app, or None.

    Hugging Face sets `SPACE_HOST` for every Space. ModelScope sets nothing
    this code can rely on -- `STUDIO_HOST`, and `SPACE_HOST` for Gradio,
    only while the Studio's OAuth settings are on (batch 177) -- so a
    Studio must name itself with `VENASTINE_PUBLIC_URL`, and
    without it single-user mode is refused.
    """
    env = os.environ if env is None else env
    explicit = env.get("VENASTINE_PUBLIC_URL", "").strip().rstrip("/")
    if explicit:
        return explicit
    host = env.get("SPACE_HOST", "").strip()
    return f"https://{host}" if host else None


def not_found_is_private(url: Optional[str], env=None) -> bool:
    """Whether *url* is the address Hugging Face gives this Space, where a
    404 means private rather than absent."""
    env = os.environ if env is None else env
    host = env.get("SPACE_HOST", "").strip().lower()
    if not url or not host:
        return False
    try:
        return (urlsplit(url).hostname or "") == host
    except ValueError:
        return False


def _anonymous_get(url: str) -> tuple[int, str]:
    import httpx

    response = httpx.get(url, timeout=15, follow_redirects=False,
                         headers={"Cache-Control": "no-cache"})
    return response.status_code, response.text[:2000]


class ReachabilityGate:
    """Decides, and re-decides every `CACHE_S`, whether single-user mode may
    run. `allowed()` is the only question; `reason` says why not."""

    def __init__(self, url: Optional[str], *,
                 not_found_is_private: bool = False,
                 get: Callable[[str], tuple[int, str]] = _anonymous_get,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.url = url
        self._private = _PRIVATE_STATUSES | (
            {404} if not_found_is_private else set())
        self._get = get
        self._clock = clock
        self._checked_at: Optional[float] = None
        self._allowed = False
        self.reason = "not checked yet"

    def _check(self) -> bool:
        if not self.url:
            self.reason = ("this deployment has no public URL to test "
                           "(set VENASTINE_PUBLIC_URL)")
            return False
        try:
            status, body = self._get(f"{self.url}/healthz")
        except Exception as exc:  # noqa: BLE001 -- undecidable means refuse
            self.reason = (f"could not tell whether it is private "
                           f"({type(exc).__name__})")
            return False
        if HEALTH_MARKER in body:
            self.reason = ("it answers anyone who asks: make the Space or "
                           "Studio private, or remove VENASTINE_SINGLE_USER")
            return False
        if status not in self._private:
            self.reason = ("could not tell whether it is private "
                           f"(anonymous health check answered HTTP {status})")
            return False
        self.reason = ""
        return True

    def forget(self) -> None:
        """Ask again at the next `allowed()`. For the answer taken before
        this app listens: it describes a deployment with nothing behind its
        address yet, which is not the one visitors reach."""
        self._checked_at = None

    def allowed(self) -> bool:
        now = self._clock()
        if self._checked_at is None or now - self._checked_at >= CACHE_S:
            self._allowed = self._check()
            self._checked_at = now
            if not self._allowed:
                logger.warning("single-user mode refused: %s", self.reason)
        return self._allowed


def unlock_config(write: bool = True) -> list:
    """Turn on what single-user mode offers, in `config.yaml` itself.

    Returns the names that changed. Each goes through `config_edit.propose`,
    which validates the WHOLE document before anything is written, and a
    name already true is left alone -- so a second start writes nothing.
    Each is written through `config_edit.commit`, which keeps an edit saved
    since the proposal was built (ROADMAP_v3 §119).
    """
    import config_edit

    changed = []
    for name in UNLOCKED:
        if config_edit.file_value(name) is True:
            continue
        proposal = config_edit.propose(name, True)
        if write:
            config_edit.commit(proposal)
        changed.append(name)
    return changed
