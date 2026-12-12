"""Reading what a run cost, and naming the provider it ran on.

USAGE. The harness writes `--usage-json` when its chat run ends
(`core/usage_export.py`): by source, then by (provider, model), each with
the provider's own counts. Harbor wants one total per trial. Every source
is the trial's -- subagents and harness runs are spend the agent caused --
so the totals add across sources, but only a count some call reported:
a count that no call reported stays None, never 0 (the harness's §97
rule, and the spec's "unknown usage is not zero").

Harbor's `n_input_tokens` INCLUDES cached tokens, and so does the
harness's `input_tokens` (§97 UF5), so neither is adjusted.

PROVIDERS. Harbor names a model `provider/model` in LiteLLM's spelling;
the harness names providers by its own entries in providers.json.example.
`PROVIDERS` maps one onto the other for the providers both know.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

FORMAT = "venastine-usage"

#: LiteLLM provider prefix -> the harness's provider entry.
PROVIDERS = {
    "openai": "OPENAI",
    "anthropic": "ANTHROPIC",
    "gemini": "GOOGLE",
    "deepseek": "DEEPSEEK",
    "dashscope": "QWEN",
    "xai": "GROK",
    "mistral": "MISTRAL",
    "groq": "GROQ",
    "together_ai": "TOGETHERAI",
    "fireworks_ai": "FIREWORKS",
    "openrouter": "OPENROUTER",
    "cohere": "COHERE",
    "perplexity": "PERPLEXITY",
}


def harness_provider(harbor_provider: str | None,
                     override: str | None = None) -> str:
    """The harness entry to run on: `override` if given, else the mapped
    name. An unknown provider is an error, so a run never lands on a
    provider nobody chose."""
    if override:
        return override
    name = PROVIDERS.get((harbor_provider or "").lower())
    if name is None:
        raise ValueError(
            f"no harness provider for {harbor_provider!r}: pass "
            "--ak venastine_provider=NAME with an entry from "
            "providers.json.example")
    return name


@dataclass
class Totals:
    input_tokens: int | None = None
    cache_tokens: int | None = None
    output_tokens: int | None = None
    calls: int = 0
    by_model: dict = field(default_factory=dict)


def _add(current, value):
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        return current
    return value if current is None else current + value


def read(path) -> Totals | None:
    """The totals in a usage file, or None if there is no readable one."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        return None
    totals = Totals()
    for blocks in (data.get("sources") or {}).values():
        for block in blocks or ():
            if not isinstance(block, dict):
                continue
            counts = block.get("totals") or {}
            cache = _add(_add(None, counts.get("cache_read_tokens")),
                         counts.get("cache_write_tokens"))
            totals.input_tokens = _add(totals.input_tokens,
                                       counts.get("input_tokens"))
            totals.cache_tokens = _add(totals.cache_tokens, cache)
            totals.output_tokens = _add(totals.output_tokens,
                                        counts.get("output_tokens"))
            calls = block.get("calls")
            totals.calls += calls if isinstance(calls, int) else 0
            name = f"{block.get('provider', '')}/{block.get('model', '')}"
            model = totals.by_model.setdefault(
                name, {"input_tokens": None, "cache_tokens": None,
                       "output_tokens": None})
            model["input_tokens"] = _add(model["input_tokens"],
                                         counts.get("input_tokens"))
            model["cache_tokens"] = _add(model["cache_tokens"], cache)
            model["output_tokens"] = _add(model["output_tokens"],
                                          counts.get("output_tokens"))
    return totals
