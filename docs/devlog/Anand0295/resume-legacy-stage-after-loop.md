# Allow legacy_stage to resume after completing 6a/6b loop (#414)

**Decided:** Track `in_loop` across `LEGACY_STAGE_LINES` in `core/reasoning/resume.py` instead of returning early on the first loop prefix.

**Rejected:** Adding new trace markers, since legacy traces are already recorded.
