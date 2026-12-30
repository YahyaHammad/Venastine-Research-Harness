# Resolve uppercase and alias names in authority_key (#409)

**Decided:** Resolve the canonical key via `config_moves.new_names(name.lower())` inside `config_edit.authority_key()` without building the settings catalogue.

**Rejected:** Calling `find(name)` (which rebuilds `catalogue()` on every call and fails when `config.yaml` is absent), or only lowercasing `name` (which misses renamed and split aliases such as `ALLOW_HOST_BACKEND`, `TOOL_PERMISSIONS.SHELL`, and `allow_unisolated_host_commands`).
