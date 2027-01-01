# Keep the last reasoning fragment with the rest of the thought

**Decided** to yield reasoning first when a provider packs it and the start of the answer into one delta. The first answer token closes the thinking span in the live transcript.

**Rejected** buffering in the transcript. The client already has both fragments together and can emit them in order without waiting for another chunk.
