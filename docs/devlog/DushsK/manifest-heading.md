# Prefer a Markdown heading over opening metadata

**Decided:** Look for a heading in the same bounded prefix and keep a fallback for documents without one. Ignore headings inside front matter, comments and fenced examples. Keep the existing first-line behavior for non-Markdown inputs.

**Rejected:** Reading the whole file or using the YAML title. The index is built for every root document, and a metadata title is not the heading a reader sees.
