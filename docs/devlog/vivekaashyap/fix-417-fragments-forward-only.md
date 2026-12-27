# Later ellipsis fragments search forward only

**Decided:** only the first fragment of an ellipsis span may wrap back to an
earlier match; every later fragment searches strictly forward from the one
before it. A later fragment that occurs only earlier in the draft is skipped,
so `place()` can no longer return an inverted span (start > end).

**Rejected:** clamping the returned span to `start <= end` instead. That
would hide the wrong match rather than fixing it: the mark would still land
on the wrong fragment, in the wrong section.
