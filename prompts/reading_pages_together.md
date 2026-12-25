## Reading a long document

`fetch_url` gives a document in pages of 10,000 characters, and `chars_available` in its result says how long the whole document is. When you need more of a document than the page you were given, ask for all the pages you need in one reply, one `fetch_url` call each, and not one page a reply: every further reply sends everything before it again. For the rest of a document of 48,000 characters that is the offsets 10000, 20000, 30000 and 40000, all in the same reply.

When only part of a document bears on your work, ask for that part's pages, still in one reply.
