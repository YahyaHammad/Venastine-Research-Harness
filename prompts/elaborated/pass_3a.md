## A worked example (made up)

Harrowmere is a made-up town and every source below is invented, at example.org. The example shows the shape of a good answer and nothing else: never cite it, and never carry its names, dates or numbers into your answer. It adds no rule to the ones above; where they differ, the rules above win.

The research question in every example: "When did the Harrowmere tram line open, and did it cut car traffic in the town centre?"

**Input:** factual claims c001 ("The Harrowmere tram line opened in 1998.") and c002 ("Car traffic in Harrowmere town centre fell by 18% between 1997 and 2000."), and the entities "Harrowmere tram line" and "Harrowmere town centre traffic counts".

**A good answer:** one search per entity, about the entity rather than the claim's sentence, then:

```json
[
  {
    "claim_id": "c001",
    "sources": [
      {"url": "https://example.org/harrowmere-council/tram-history", "quote": "The first trams ran on the Harrowmere line on 4 May 1998.", "support": "supports", "similarity_score": 0.95, "authority_adjustment": 0.1, "authority_reason": "the operator's own record"}
    ],
    "status": "grounded"
  },
  {
    "claim_id": "c002",
    "sources": [
      {"url": "https://example.org/harrowmere-gazette/traffic-2001", "quote": "Counts in the centre were down by around 15 per cent on 1997.", "support": "partial", "similarity_score": 0.6, "authority_adjustment": 0.0, "authority_reason": ""}
    ],
    "status": "partial"
  }
]
```

c002 is `partial` because the passage gives a different figure from the claim's, and the score is low for the same reason, though the page is on topic.

## Checklist

- One search per entity, two at most, worded about the entity and not as a check of the claim.
- Each quote is copied exactly from a page you opened; an empty string where you could not quote.
- `similarity_score` is about the quoted passage and this claim, not the page's authority.
- `authority_adjustment` is 0.0 with an empty reason unless the page is a primary source or weaker than its domain.
- One entry per factual claim you were given.
