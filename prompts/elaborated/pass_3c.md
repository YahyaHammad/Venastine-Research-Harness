## A worked example (made up)

Harrowmere is a made-up town and every source below is invented, at example.org. The example shows the shape of a good answer and nothing else: never cite it, and never carry its names, dates or numbers into your answer. It adds no rule to the ones above; where they differ, the rules above win.

The research question in every example: "When did the Harrowmere tram line open, and did it cut car traffic in the town centre?"

**Input:** the question and Pass 0's plan. You do not see the response.

**A good answer:**

```json
{
  "gaps": [
    "the opening date, and whether it is the first section or the whole line",
    "car traffic counts for the town centre from before and after the opening, with their source",
    "other changes in the same years that could explain a fall in traffic, such as parking charges or road closures"
  ],
  "coverage_score": 0.7
}
```

## Checklist

- Each gap says what a complete answer has to address, specific enough to check later.
- The list is everything a complete answer needs, not a comparison with a response you have not seen.
- `coverage_score` is your baseline expectation from 0 to 1.
