# Say when a provider stopped a reply, and run nothing it holds

2026-12-31. Part 1 of two (#514). ROADMAP_v4 §179 has the decisions in full, SF1 to SF7.

**Found:** a provider's filter can stop a reply after some of its text has arrived. Every provider says so, and we read
it only when nothing had arrived. So half an answer was stored and shown as a whole one, a research pass worked on from
it, and a tool call in it went ahead with its usual approval. Reproduced through the real SDKs, with a local server
answering for each provider.

**Decided:**

- **The turn ends as `refused`, and the text stays.** ROADMAP_v3 §126 (NR3) kept the text, because it is the person's to
  read. That stands. What was missing is the word that it isn't the whole answer. This amends a locked decision, by the
  owner's choice.
- **No tool call in the reply runs, not even one that arrived whole.** The calls belong to a reply that was withdrawn, and
  the last one may have been cut anywhere. Each gets an error as its result, because a call with no result leaves a
  conversation the provider refuses to continue.
- **The provider's reason is shown**, when it gives one: its category and its sentence, redacted and cut to 300
  characters like every other text a provider sends.
- **OpenAI's `cyber_policy` error is the same stop, and isn't retried.** OpenAI documents the code without an error type,
  and an error with no known type in an open stream counts as a connection problem, so the declined request went out
  twice more. Its two siblings in the SDK's own list, Azure's `content_filter` and OpenRouter's two types are read the
  same way.
- **A JSON pass isn't asked to correct a stopped answer**, and a batch isn't asked again in halves. "Your reply did not
  parse" is false about an answer that was stopped, and the same content would be declined again.
- **A stopped summary never replaces a conversation.** Half a summary is worse than a long history, which is still there.

**Rejected:**

- **Taking the stopped turn out of the conversation**, which Anthropic's page advises. NR3 keeps it, and quietly removing
  what a person saw is worse than a later turn being declined with a clear error.
- **Running a call that arrived whole.** Nothing says whether the filter stopped the reply because of it.
- **Failing a research pass that has text.** The rule for a pass that ended early is to use what it returned and write it
  in the trace, and this is the same case.
- **Reading the provider's sentence to find a refusal.** No two word it alike. Only codes are read.

**Left out:** a model that declines in its own words, which no provider marks, and trying another model, which is part 2.

**Not measured:** a real refusal. The spellings are the pinned SDKs' and the providers' documentation.
