# Fix 499: print a failed run's error once

## Decided
- Mark log records for workers that already print their own failure (`already_shown`) in `on_worker_state_changed`, and skip marked records in `TranscriptLogHandler.emit`, so a failed run's error is printed once in the transcript.
- The log record itself is kept, so `logs/app.log` still gets the full traceback and the pop-up still shows.
- The workers that print their own failure are listed in one place: `research`, `agent-turn`, `one-shot`.

## Rejected
- Stopping the re-raise or not logging at all, since the traceback would be lost.
