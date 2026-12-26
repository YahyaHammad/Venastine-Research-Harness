# Number links with visible text

**Decided:** Wait until the anchor closes to allocate a number. At that point the renderer knows whether it emitted any text for the link.

**Rejected:** Removing unused URLs afterwards would leave gaps in the numbering and would be too late to recover links skipped at the limit.
