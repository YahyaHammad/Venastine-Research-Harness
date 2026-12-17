## A worked example (made up)

Harrowmere is a made-up town and every source below is invented, at example.org. The example shows the shape of a good answer and nothing else: never cite it, and never carry its names, dates or numbers into your answer. It adds no rule to the ones above; where they differ, the rules above win.

The research question in every example: "When did the Harrowmere tram line open, and did it cut car traffic in the town centre?"

**Input:** how to look ("the run's sources first"), the sources the run read, and claims c001 and c003 with their grounding, critic findings and flags.

**A good answer:**

```json
[
  {
    "claim_id": "c001",
    "verdict": "searched, none found",
    "falsifiers": [
      {"observation": "a council or news record of trams carrying passengers on the line before 1998", "class": "contrary_observation", "outcome": "not found", "evidence": []}
    ],
    "reason": ""
  },
  {
    "claim_id": "c003",
    "verdict": "disconfirming evidence found",
    "falsifiers": [
      {"observation": "another change in 1998 to 2000 that the traffic counts' own source credits with the fall", "class": "overreach", "outcome": "found", "evidence": [{"url": "https://example.org/harrowmere-gazette/traffic-2001", "quote": "Officers put most of the drop down to the new parking charges introduced in 1999."}]}
    ]
  }
]
```

c003's falsifier is found, with a quote copied from a page the run read. c001's is looked for and not found, so its evidence is empty.

## Checklist

- Each falsifier is an observation a search could find or fail to find, not "evidence to the contrary".
- You looked for the observation itself, where the input's "How to look" says.
- A found falsifier has a URL and a quote copied exactly; anything you could not quote is "not found".
- Something that only makes a claim less certain is not a finding.
- One entry per claim you were given.
