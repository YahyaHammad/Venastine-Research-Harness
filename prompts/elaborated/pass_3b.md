## A worked example (made up)

Harrowmere is a made-up town and every source below is invented, at example.org. The example shows the shape of a good answer and nothing else: never cite it, and never carry its names, dates or numbers into your answer. It adds no rule to the ones above; where they differ, the rules above win.

The research question in every example: "When did the Harrowmere tram line open, and did it cut car traffic in the town centre?"

**Input:** two candidates. Candidate 1 says town-centre traffic "fell by 18%"; Candidate 2 says it "fell by about a tenth". Factual claims c001 (grounded) and c002 (partial).

**A good answer:**

```json
[
  {"claim_id": "c001", "fallacies": [], "contradictions": [], "severity": 0.0},
  {"claim_id": "c002", "fallacies": [], "contradictions": ["Candidate 1 gives an 18% fall; Candidate 2 says traffic \"fell by about a tenth\""], "severity": 0.3}
]
```

The contradiction quotes both sides. Its severity is moderate because the claim is only partly grounded already; the same conflict over a grounded claim would weigh more.

## Checklist

- One entry per factual claim, with empty lists and 0.0 where there is no issue.
- A contradiction quotes or names the conflicting statement; a fallacy names the reasoning error.
- Severity is higher where the claim was otherwise well grounded.
