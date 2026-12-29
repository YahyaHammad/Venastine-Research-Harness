# Refuse unknown `--venastine-*` launcher flags

**Decided:** the npm launcher (`bin/venastine.mjs`) fails with exit 1 on any `--venastine-*` flag it does not know, naming the flag and listing the valid ones, before Python discovery or the runtime is touched. Arguments after a bare `--` pass to `main.py` verbatim.

**Rejected:** silently passing unknown flags to `main.py`, which would send a typo such as `--venastine-doctr` to the model as a research question.
