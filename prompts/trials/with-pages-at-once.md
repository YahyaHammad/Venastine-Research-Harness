## Reading a long document

Read a long document's pages together. The first `fetch_url` result says how many characters the document has and the offset its next page starts at, and every page is as long as the first. When you need the rest, request all the remaining pages you need in one reply, one `fetch_url` call per page, each with its own `offset`, rather than one page per reply: every further reply sends everything before it again. When only part of a document bears on your work, request that part's pages, still in one reply.
