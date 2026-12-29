# Price what a fold leaves at the provider's own rate

2026-12-30

**Found:** after a compaction the size shown was several times the real one. The owner reported 200-300k shown after
folding 400-500k, and 50-100k on the next turn, with two models that are sent their reasoning back. ROADMAP_v3 §128 (CX2)
took the folded part off the provider's last count at 4 characters a token. That is about right for prose and code, but
records and hashes run at 1 to 2, and the reasoning a provider is sent back wasn't counted at all. Whatever the folded
part had cost beyond the estimate stayed in the figure as if it were still in the conversation.

It was only the figure. A fold is still started by the provider's real count, and the reasoning from before it isn't
sent again; `test_none_of_the_folded_reasoning_goes_back` shows that. On a small context window, though, a figure that
high could start a second fold before the next call.

**Decided** (the first is the owner's choice, and amends CX2, also theirs):

- **Learn the rate from the provider's last count.** The loop keeps the size of each counted call in characters beside
  its token count, and a fold prices what is left at that rate. It adds no dependency and fits each model by itself.
- **Count what is really sent:** the system prompt, the tool schemas, and stored reasoning only where the request carries
  it. `sent_reasoning_chars` is in `core/client.py` beside the rules it follows, and a test holds it against the request.
- **Keep the counted call through a fold.** A second fold before any call reads the same count, not the first estimate.
  A call that reports no usage drops it, since the thread has left that provider.
- **`estimated_tokens` and `_chars` are unchanged.** The keep floors, the pin cap and a thread nothing has counted still
  use them, and the compactor is never given the reasoning they leave out.
- **A thread last counted by an earlier version** is scaled by its view alone. That leaves out the system prompt and the
  tools, so it reads low by those until the next call.

**Rejected:**

- **A tokenizer** (transformers, or tokenizers alone at about 40 MB). The owner's reasons: one more import with its own
  licence and upstream security problems to look after, and large for the job. It would also need a vocabulary download,
  and anyone without it would keep the wrong number.
- **Counting the reasoning and keeping the subtraction.** Data in the folded part would still be left behind.
- **Pricing the system prompt and the tools at 4 characters a token, and only the rest at the learned rate.** Closer on
  threads full of data (at most 7% over, against 35%), but up to 14% under elsewhere, and it assumes a rate again.

**Measured:** 36 made-up threads of about 450,000 tokens, from this repository's text and random records and hashes, with
three sizes of system prompt, counted by a rough tokenizer. The old figure was 1.9 to 5.3 times the real size. The new one
is 0.93 to 1.35 times, and the highest are threads of nothing but data. Taking the size takes 19 ms on a request of 7
million characters.
