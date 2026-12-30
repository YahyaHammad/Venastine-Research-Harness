# Flatten JSON Schema type arrays in _reduce_for_google (#420)

**Decided:** Separate `"null"` to `nullable=True`, collapse single-type lists to scalar `"type"`, and expand multi-type lists to `anyOf` inside `_reduce_for_google()`.

**Rejected:** Mutating MCP tool schemas at registration time, so non-Google providers keep receiving unmodified schemas.
