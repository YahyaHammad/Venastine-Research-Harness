## A worked example (made up)

Harrowmere is a made-up town and every source below is invented, at example.org. The example shows the shape of a good answer and nothing else: never cite it, and never carry its names, dates or numbers into your answer. It adds no rule to the ones above; where they differ, the rules above win.

The research question in every example: "When did the Harrowmere tram line open, and did it cut car traffic in the town centre?"

**Input:** the two claims Pass 6a revised, c002 and c003, with their new text.

**A good answer:**

```json
{
  "grounding": [
    {"claim_id": "c002", "sources": [{"url": "https://example.org/harrowmere-gazette/traffic-2001", "quote": "Counts in the centre were down by around 15 per cent on 1997.", "support": "supports", "similarity_score": 0.9, "authority_adjustment": 0.0, "authority_reason": ""}], "status": "grounded"},
    {"claim_id": "c003", "sources": [{"url": "https://example.org/harrowmere-gazette/traffic-2001", "quote": "Officers put most of the drop down to the new parking charges introduced in 1999.", "support": "supports", "similarity_score": 0.85, "authority_adjustment": 0.0, "authority_reason": ""}], "status": "grounded"}
  ],
  "critic": [
    {"claim_id": "c002", "fallacies": [], "contradictions": [], "severity": 0.0},
    {"claim_id": "c003", "fallacies": [], "contradictions": [], "severity": 0.0}
  ]
}
```

The same page that left the old c002 only partly grounded now supports the revision, and its score is taken again against the new wording.

## Checklist

- Every claim you were given has an entry in both lists.
- Status, support and score are judged against the REVISED text.
- Quotes are copied again from the page, not carried over from the earlier pass.
