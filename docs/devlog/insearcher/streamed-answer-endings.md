# Trailing newlines in streamed answers

**Decided:** Check the saved answer as well as the rows on screen. A stream can display the right rows and still lose a newline from the text that `/copy last` returns.

**Rejected:** Testing only answers with one trailing newline. If an answer ends in two, stripping both removes an intentional blank line.
