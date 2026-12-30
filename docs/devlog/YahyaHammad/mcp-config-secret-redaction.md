# Validate MCP env/headers/cwd values and redact connect-failure diagnostics

2026-12-29

**Decided:**

- **Validate `env` and `headers` entry types, reject control characters (`\r`, `\n`, `\x00`) in `headers`, and require string `cwd` in `mcp_client/config.py:_parse_entry()`.** Malformed entries fail by name (`transport="unknown"`, cleared `env`/`headers`/`cwd`) naming only the key and type—never the value—so a non-string `env` entry never reaches `StdioServerParameters` and cannot echo its raw value in a Pydantic `ValidationError`.
- **Sanitize MCP failure messages in `mcp_client/client.py:MCPClient._reason()` as defense in depth.** Format `pydantic.ValidationError` with `include_input=False`, strip raw header bytes from `h11` `Illegal header value` errors, and pass connect/close failure strings through configured header/env literal scrubbing (for non-plugin configs) and `safety.policy_enforcement.redact_diagnostic_text()` before they reach `self.failures`, `app.log`, or `stderr`.
