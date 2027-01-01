# End a streamed table at the next code fence

## Decided

Give a fence precedence over a table row in `commit_span`, as `split_blocks` already does.
This lets the transcript draw the table while it waits for the code block to close,
even when the fence's info string contains a pipe.

## Rejected

Changing how table cells handle pipes would affect ordinary rows. The stream can
recognise the fence before it needs to parse a row.
