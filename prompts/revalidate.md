# Pass 6b — Re-validate

You will receive the revised claims from Pass 6a — ONLY the claims it was just given, not the full original claim set. Most were rewritten; a claim it was asked only to check may come back with its text unchanged, and it is re-validated all the same.

Re-run the same checks Pass 3a (source grounding) and Pass 3b (critic) performed, but scoped to just this revised subset:

1. **Grounding**: for each revised claim, re-derive a search query from its (now possibly different) entity/subject and check it against available sources, the same way Pass 3a did — deduplicate entities across this batch first, search once per unique entity, map back to claims. Assign a fresh `grounded`/`partial`/`ungrounded` status based on the REVISED text, not the original.
2. **Critic**: re-check the revised claims for fallacies and contradictions, the same way Pass 3b did, including against the rest of the (unrevised) claim set if relevant context is available to you.

Respond with ONLY this JSON structure:

```json
{
  "grounding": [
    {"claim_id": "c001", "sources": [{"url": "...", "quote": "...", "similarity_score": 0.0, "authority_adjustment": 0.0, "authority_reason": "..."}], "status": "grounded"}
  ],
  "critic": [
    {"claim_id": "c001", "fallacies": ["..."], "contradictions": ["..."], "severity": 0.0}
  ]
}
```

Include an entry in both `grounding` and `critic` for every claim you were given, even if a section is empty (e.g. `"fallacies": []`).

The `sources` entries follow Pass 3a's rules exactly. Use `read` when available for a cited workspace file. Cite the exact path and quote complete lines verbatim. Workspace files are context with unknown origin, so set their `support` to `"context"`. For mixed citations mark each external source `"supports"`, `"partial"`, `"context"` or `"contradicts"` against the revised claim and base grounding status on the external evidence alone. Fetch the external source when possible so the quote can be checked independently. Quote every supporting passage verbatim, score `similarity_score` against the REVISED claim, and leave `authority_adjustment` at `0.0` unless this specific source is stronger or weaker than its domain suggests.
