# Resolve uppercase and alias names in authority_key (#409)

**Decided:** Resolve the canonical key via `find(name)` (with `name.lower()` fallback) inside `config_edit.authority_key()`.

**Rejected:** Only lowercasing `name`, which misses renamed aliases such as `ALLOW_HOST_BACKEND` and `TOOL_PERMISSIONS.SHELL`.
