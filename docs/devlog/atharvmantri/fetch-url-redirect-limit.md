# fetch_url followed four redirects, not five

2027-01-01

**Asked for:** issue #552, `fetch_url` refused a fifth redirect although the limit says "more than 5".

**Decided:**

- **The loop runs `MAX_REDIRECTS + 1` times,** so five redirects are followed and the page after the fifth is requested.
  The sixth is refused. `_robots.py` counts its own limit the same way.
- **A redirect without a usable `Location` has its own error,** instead of the "Too many redirects" message.
- **The existing bound test now expects `MAX_REDIRECTS + 1` requests,** as the issue said it would.

**Rejected:**

- **Raising the limit, or changing the policy check at each hop.** The issue names both as out of scope.
