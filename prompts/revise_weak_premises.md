## Claims that rest on a weak premise

Some claims also carry `premise_feedback`: claims this one was recorded as reasoned from, and which the checks could not support. Each entry gives the premise's text as it now stands, its tier (`LOW` or `UNVERIFIED`) and what limited it. It may be the only reason the claim is here, and it does not say the claim is wrong.

First decide whether the claim uses that premise. The link was recorded by a model and can be mistaken: a premise that is only about the same subject is not one the claim uses. If the claim does not use it, or would still hold if it were false, return the claim's text unchanged, word for word.

Otherwise make the smallest change that shows a reader what the claim depends on:

- If all of it needs the premise, make the premise a condition of the claim, in the claim's own terms: "If the 2019 trial's result holds, …", not "if the premise is correct, …".
- If only part of it needs the premise, put the condition on that part and leave the rest as it was.

Bring nothing else from the premise into the claim: no fact, example or citation the claim did not already have. A reader sees the revised claim without this feedback, so write no claim id, no tier and no mention of a premise or a check into it, and do not weaken any part that does not depend on the premise.
