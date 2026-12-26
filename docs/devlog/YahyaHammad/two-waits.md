# Two waits taken out of the harness

2026-12-27

Found while profiling the harness for a slow test suite.

**Decided:**

- **Closing a ChatGPT sign-in no longer takes up to half a second.** `close()` waits for the listener's loop to look up,
  which Python's `serve_forever` does every 0.5 s unless told otherwise. It is told 0.05 s, for the short time a sign-in
  is open.
- **A streamed answer is no longer re-read line by line for each piece that arrives.** Whether the text so far ends
  inside a code block was worked out from every line of it. Now it goes from one fence to the next, which takes half the
  time on an answer full of code and less on prose. For a 50 KB answer with a code block every 100 characters, a piece
  costs 168 µs instead of 317. The answer, and what is drawn of it when, are the same: a test compares the two ways of
  counting on every text of up to five pieces out of eight.

**Rejected:**

- **Keeping a running count of the fences beside the text.** It would not grow with the answer at all, but three other
  places rewrite that text, and each would have to keep the count right.
- **A selector or an event in place of the listener's loop.** It would close at once, for more code than 0.05 s is worth.
