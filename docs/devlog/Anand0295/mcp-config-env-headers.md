# Validate env and headers as objects in mcp_client/config.py (#408)

**Decided:** Check that non-`None` `env` and `headers` values are `dict` instances in `_parse_entry()`, falling back to `{}` and recording a named `transport="unknown"` failure.

**Rejected:** Catching `TypeError` inside `ServerConfig.describe()`, which would hide malformed config entries from diagnostics.
