# The exponential density below zero

2027-01-01

**Asked for:** issue #520, `distribution_pdf` for the exponential returned `2*exp(2)` at `x=-1`, while the CDF said 0.

**Decided:**

- **The PDF is 0 for `x < 0`,** in the same place the discrete branch returns 0 for a value outside its support.
- **Only the exponential is changed.** The issue found the uniform and normal distributions correct.

**Rejected:**

- **A general support check for every distribution.** Nothing else was found wrong, so it would be code for a case that does not exist.
