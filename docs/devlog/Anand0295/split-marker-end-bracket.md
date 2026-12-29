# Avoid splitting [L<n>] markers after opening bracket (#404)

**Decided:** Search up to `min(len(text), end + 1)` in `split_marker_end()` so a boundary between `[` and `L` advances past `]`.

**Rejected:** Changing `_held_page` caller offsets, since `split_marker_end` owns the marker boundary invariant.
