# Show stale not_applicable cells as not run in study.status() (#418)

**Decided:** Pass `is_na=not_applicable(state, case.id, arm)` into `_cell_status()` in `core/reasoning/study.py`.

**Rejected:** Mutating persisted study state on read.
