## A worked example (made up)

Harrowmere is a made-up town and every source below is invented, at example.org. The example shows the shape of a good answer and nothing else: never cite it, and never carry its names, dates or numbers into your answer. It adds no rule to the ones above; where they differ, the rules above win.

The research question in every example: "When did the Harrowmere tram line open, and did it cut car traffic in the town centre?"

**Input:** the question, claims c001 to c004, their grounding, the critic findings and the completeness findings.

**A good answer:**

```json
{
  "hidden_premises": ["that a fall in traffic after the opening was caused by the opening"],
  "framing_issues": ["the question asks whether the tram cut traffic, which invites a yes or no where the evidence may only show a change at the same time"],
  "domain_gaps": ["no traffic counts from a comparable town without a tram"],
  "per_claim_flags": {
    "c003": ["rests on the premise that the fall was caused by the tram, with no account of other changes in those years"],
    "c004": ["extrapolates from c003's causal premise"]
  }
}
```

c001 and c002 have no flag, so they are left out rather than given empty lists.

## Checklist

- Premises, framing and gaps are named specifically enough to act on.
- `per_claim_flags` holds only claims that have a flag, keyed by their ids.
- A flag says which assumption or framing the claim rests on.
