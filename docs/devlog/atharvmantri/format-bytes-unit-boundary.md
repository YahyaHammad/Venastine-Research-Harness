# format_bytes at a unit boundary

2027-01-01

**Asked for:** issue #547, `format_bytes` and `format_bytes_short` showed `1000.0 kB` and `1000M`.

**Decided:**

- **The unit follows the rounded value,** as `short_count` in `tui/meters.py` does. A size that rounds up to 1000 of
  one unit is shown in the next unit.
- **`format_bytes_short` checks the 10-unit cut on the rounded value too,** so 9,990,000 reads `10M`, not `10.0M`.

**Rejected:**

- **Binary units.** The issue names them as not wanted, and the ceilings are decimal (IO9).
