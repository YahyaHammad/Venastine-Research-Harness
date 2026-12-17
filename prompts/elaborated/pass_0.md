## A worked example (made up)

Harrowmere is a made-up town and every source below is invented, at example.org. The example shows the shape of a good answer and nothing else: never cite it, and never carry its names, dates or numbers into your answer. It adds no rule to the ones above; where they differ, the rules above win.

The research question in every example: "When did the Harrowmere tram line open, and did it cut car traffic in the town centre?"

**Input:** the question alone.

**A good answer:**

```json
{
  "expected_claim_types": ["factual: the opening date", "factual: traffic counts before and after", "synthesis: whether the tram caused any change"],
  "key_entities_or_subjects": ["Harrowmere tram line", "Harrowmere town centre traffic counts"],
  "expected_source_domains": ["the town council's own records", "local news archives", "transport studies of the town"],
  "anticipated_gaps_or_edge_cases": ["other changes in the same years, such as new parking charges, that could explain a fall in traffic", "whether 'opened' means the first section or the full line"],
  "notes": "A complete answer gives a sourced opening date, traffic figures from before and after with their source, and says what else changed at the time before crediting the tram."
}
```

## Checklist

- You have not answered the question; you have said what an answer should contain.
- `key_entities_or_subjects` is a list of names, each written the same way it will be searched.
- Each gap is specific enough to check later, not "more detail".
