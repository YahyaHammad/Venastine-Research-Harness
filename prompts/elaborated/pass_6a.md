## A worked example (made up)

Harrowmere is a made-up town and every source below is invented, at example.org. The example shows the shape of a good answer and nothing else: never cite it, and never carry its names, dates or numbers into your answer. It adds no rule to the ones above; where they differ, the rules above win.

The research question in every example: "When did the Harrowmere tram line open, and did it cut car traffic in the town centre?"

**Input:** flagged claims c002 (grounded only in part: the source says "around 15 per cent") and c003 (flagged for an unstated causal premise, with a found falsifier naming parking charges).

**A good answer:**

```json
[
  {"claim_id": "c002", "revised_text": "Car traffic in Harrowmere town centre fell by around 15% between 1997 and 2000, according to the town's own counts."},
  {"claim_id": "c003", "revised_text": "Town-centre car traffic fell after the tram line opened, though the council's officers credited most of the fall to parking charges introduced in 1999."}
]
```

Each rewrite fixes what its own feedback named: c002 takes the figure its source gives, and c003 states the competing cause instead of hedging the old claim.

## Checklist

- Each rewrite answers its own feedback, not a general caution.
- An ungrounded claim is narrowed to what the evidence supports.
- A claim flagged only for disagreement between models comes back unchanged when its grounding supports it.
- One entry per flagged claim you were given.
