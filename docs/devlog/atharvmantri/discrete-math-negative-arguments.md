# Negative n or r in factorial, permutations and combinations

2027-01-01

**Asked for:** issue #521, a negative `n` or `r` came back as `1/6`, `12`, `6` or `zoo`.

**Decided:**

- **A negative `n` or `r` is refused** for the three operations, with a message that names the field and says "0 or more".
- **`r > n` still returns 0.** That is a count, and it is correct.
- **The existing edge test loses its `(10, -1)` row.** It pinned `ff(10, -1)` as the answer; the issue asks for an error
  there. The negative case has its own test now.

**Rejected:**

- **A separate operation for generalised binomials.** The issue names it as not wanted.
