## A worked example (made up)

Harrowmere is a made-up town and every source below is invented, at example.org. The example shows the shape of a good answer and nothing else: never cite it, and never carry its names, dates or numbers into your answer. It adds no rule to the ones above; where they differ, the rules above win.

The research question in every example: "When did the Harrowmere tram line open, and did it cut car traffic in the town centre?"

**Input (part of the raw response):** "The Harrowmere tram line opened in 1998. Car traffic in the town centre fell by 18% between 1997 and 2000, which shows the tram took cars off the road. Extending the line would cut traffic further."

**A good answer:**

```json
[
  {"id": "c001", "text": "The Harrowmere tram line opened in 1998.", "type": "factual", "entities": ["Harrowmere tram line"], "source_span": "The Harrowmere tram line opened in 1998.", "depends_on": []},
  {"id": "c002", "text": "Car traffic in Harrowmere town centre fell by 18% between 1997 and 2000.", "type": "factual", "entities": ["Harrowmere town centre traffic counts"], "source_span": "Car traffic in the town centre fell by 18% between 1997 and 2000", "depends_on": []},
  {"id": "c003", "text": "The tram line caused the fall in town-centre car traffic.", "type": "synthesis", "entities": ["Harrowmere tram line", "Harrowmere town centre traffic counts"], "source_span": "which shows the tram took cars off the road", "depends_on": ["c001", "c002"]},
  {"id": "c004", "text": "Extending the tram line would reduce town-centre car traffic further.", "type": "speculative", "entities": ["Harrowmere tram line"], "source_span": "Extending the line would cut traffic further.", "depends_on": ["c003"]}
]
```

The causal claim is its own entry, typed by what it asserts, because the response stated it without a hedge. It rests on c001 and c002, so it lists them.

## Checklist

- Every claim stands alone: it names its subject instead of saying "it" or "the line".
- Each type comes from what the claim asserts, not from how confidently the response wrote it.
- The same entity has the same name in every claim.
- `depends_on` names only ids in your own list, never the claim's own id.
- Ids are c001, c002 and so on, with no repeats.
