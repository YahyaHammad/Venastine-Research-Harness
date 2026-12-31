# Go on with a second model when a provider stops a reply

2026-12-31. Part 2 of two, on top of `stopped-replies.md` (#514). ROADMAP_v4 §180 has the decisions in full, FB1 to FB9.

**Found:** a provider's filter can stop ordinary security or biology work, and nothing in the harness went on from
there. A research run whose JSON pass was stopped failed, and had to be resumed by hand on another model.

**Decided by the owner:**

- **We switch, for every provider**, not only Claude through Anthropic's own feature. One rule, and the second model can
  be from another provider.
- **By itself, once a second model is named.** Off until then. Asking each time would hold up a run left alone.
- **Until the turn or the pass ends.** Going back after one reply could pay for a refusal at every step.
- **Half-written text is replaced**, not kept above the new answer. Both would read as one answer that repeats itself.

**Decided while building:**

- **The setting is `fallback_model`, with `/fallback`.** A project's `settings.json` can't set it: it gets the whole
  conversation, more than the critic does.
- **`general_harms` and OpenAI's `misalignment_policy_violation` aren't tried again**, beside the plan's
  `reasoning_extraction`. Anthropic never retries the first on its own servers. The second is about what the model was
  doing, not about the question.
- **Nothing is taken back until the second model is known to be usable.** Otherwise a missing key would cost the half
  answer the person already has.
- **A pass finds its way back to the second model from its own thread.** Asking a pass to fix its JSON is a new run, and
  it would have gone to the model that had just declined. The record is on the stored reply, so a resume finds it too.
- **The switch is written on the run's record as it happens**, beside dropped effort levels, not at the end. A run that
  fails later still says it.
- **The critic warning looks at both sides.** The second model can be the critic, or can stand in for the critic after
  writing the claims itself.
- **Studies are kept out.** An answer from another model isn't a result about the one being measured.

**Rejected:**

- **Rewording the request**, or telling the second model that the first declined. That is working around a filter.
- **More than one second model.** A list is a way to keep asking until someone says yes.
- **A question before each switch**, a hint to set a model after each stop, and a default model. The person chooses who
  reads their conversation.
- **Storing the stopped half beside the new answer.** The second model would read it as its own words on the next step.

**Not measured:** a real refusal. Each pair of providers was driven through the real SDKs with a local server.
