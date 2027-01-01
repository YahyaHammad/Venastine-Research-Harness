# Five fixes from the audit before 0.4.0

2026-12-27

An audit of the prompts and the harness, made by reading the code, gave 20 findings. These are the five worth fixing
before 0.4.0. The other 15 are recorded and wait.

**Decided:**

- **An answer that quotes a code block is read.** `parse_json_response` split the text at every three backticks, so an
  answer whose quote held some was cut there, and cut again on every retry, because a quote has to be copied exactly. The
  JSON decoder now finds where the value ends. A sentence before the fence is read past too. Two blocks, or a line before
  the fence that begins like JSON, are still refused: either could be the answer.
- **Pass 6b's example shows `support`.** The pass's text asks for it, its example left it out, and a source that says
  nothing is read as one that supports. This changes a research prompt, and it ships on the owner's exception
  (`docs/changes/recheck-support-example.jsonl`).
- **A parent is told when its subagent did not finish.** The result has `stopped_early`, a sentence naming what ended the
  run, and a background child's wake no longer says "answered".
- **Half a summary is never stored as a whole one.** A fold asked for a share of what it replaces, which on a full 1M
  window is about 135,000 tokens of a reply that stops at 32,000. A summary is now asked for at no more than half of
  `max_tokens`. The other half is for reasoning, which counts against the same limit, and for text that takes more tokens
  than the estimate. A reply that is cut all the same is asked for again at half the length, and the last one says that its
  end is missing.
- **A conversation goes on after its system prompt changed or its old turns were folded.** Anthropic's newest models
  refuse reasoning that was written before either. The request is sent once more with Anthropic's own setting to leave out
  what no longer matches, and the model is sent that for the rest of the session. The setting is a beta, so it is sent only
  after a refusal: a model that makes no such check, or a gateway that does not know the setting, never sees it.

**Rejected:**

- **Sending only the current turn's reasoning.** It needs no beta, and it loses the reasoning of every earlier turn in every
  conversation, including the ones where nothing changed.
- **Keeping the system prompt fixed and adding each change as a message.** This is the better end state, because nothing is
  left out at all. It changes how the goal, the checklist, the skills and the memories reach every model, which is a change
  of its own.
- **Leaving out the reasoning ourselves after a refusal.** Only the API can tell which blocks still match, so the reasoning of
  the turn being worked on would go too.
- **Sending the setting from the first request to a list of models.** The documentation does not say whether older models
  accept it, and the list would need an update with every release.
- **Writing a long summary in several replies.** It keeps more, and costs a call for each part and a way to join them. Raising
  `max_tokens` raises the limit on a summary with it.
- **Treating an unfinished subagent as an error.** Its last message is often useful, and an error would hide it.

**Measured:** each fix's new tests fail on the code before it and pass on it. The old and the new JSON reader were compared
on 600,000 generated texts: nothing that was read before reads differently, and 6,394 more are read. The Anthropic refusal
was reproduced with a stand-in server that makes the check itself, behind the real SDK. It was not tried on the live
service.
