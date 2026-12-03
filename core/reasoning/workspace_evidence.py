"""Workspace citations describe captured file contents, with no authority."""

import re
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit

from safety.policy_enforcement import redact_output_text

PREFIX = "workspace:"
PROVENANCE = "workspace"
LABEL = "Workspace file · origin unverified"
_DRIVE = re.compile(r"^[A-Za-z]:")
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_BASENAME = re.compile(r"(?:[\w.-]+|[^/]+\.[A-Za-z0-9_-]{1,16})$")


def path_key(value: str) -> str:
    """Recognize alternate separators without resolving a path on disk."""
    value = value.strip()
    if value.startswith(PREFIX):
        value = value[len(PREFIX):]
    elif value.lower().startswith("file:"):
        try:
            parts = urlsplit(value)
        except ValueError:
            return value
        value = unquote(parts.path)
        if parts.netloc and parts.netloc.lower() != "localhost":
            value = "//" + parts.netloc + value
        elif _DRIVE.match(value[1:]):
            value = value[1:]
    value = value.replace("\\", "/")
    while value.startswith("./"):
        value = value[2:]
    return value


def looks_local(value: str) -> bool:
    if not isinstance(value, str):
        return False
    value = value.strip()
    if value.startswith(PREFIX) or value.lower().startswith("file:") or _DRIVE.match(value):
        return True
    if _SCHEME.match(value) or value.startswith("supplied/"):
        return False
    return "/" in value or "\\" in value or bool(_BASENAME.fullmatch(value))


def is_workspace_source(source: dict) -> bool:
    return source.get("provenance") == PROVENANCE or looks_local(source.get("url") or "")


def has_workspace(sources) -> bool:
    return any(isinstance(source, dict) and is_workspace_source(source)
               for source in (sources if isinstance(sources, list) else ()))


def lacks_independent_support(sources) -> bool:
    return has_workspace(sources) and not any(
        isinstance(source, dict) and not is_workspace_source(source)
        and source.get("independent_support") in ("supports", "partial")
        for source in sources
    )


def citation_label(source: dict) -> str:
    if source.get("quote_verified") is True:
        return f"{LABEL} · quote verified in workspace"
    if source.get("quote_verified") is False:
        return f"{LABEL} · quote absent from captured text"
    return LABEL


@dataclass
class WorkspaceRead:
    path: str
    pages: list[str] = field(default_factory=list)
    complete: bool = False

    def add(self, text: str, complete: bool, max_chars: int) -> None:
        if not text:
            return
        if text in self.pages:
            self.complete |= complete
            return
        kept = text[:max(0, max_chars - sum(map(len, self.pages)))]
        if len(kept) < len(text) and text[len(kept)] != "\n":
            kept = kept.rpartition("\n")[0]
        if kept:
            self.pages.append(kept)
            self.complete |= complete and kept == text

    def verify(self, quote: str) -> bool | None:
        """Verify verbatim whole lines. A prefix of a value is not a value."""
        if not quote.strip():
            return None
        excerpt = "\n" + "\n".join(quote.splitlines()) + "\n"
        if any(excerpt in "\n" + page + "\n" for page in self.pages):
            return True
        return False if self.complete and len(self.pages) == 1 else None


def capture(result: dict, params) -> tuple[str, str, str, bool] | None:
    """Accept only successful results carrying the read handler's metadata."""
    if not isinstance(params, dict):
        return None
    if result.get("workspace_line_truncated") is True:
        return None
    path, content = result.get("workspace_path"), result.get("content")
    requested = params.get("path")
    if not all(isinstance(v, str) and v for v in (path, content, requested)):
        return None
    safe_path = redact_output_text(path)
    safe_text = redact_output_text(content)
    return (safe_path, redact_output_text(requested), safe_text,
            result.get("workspace_read_complete") is True)
