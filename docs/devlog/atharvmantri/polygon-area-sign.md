# An area is not negative

2027-01-01

**Asked for:** issue #519, `polygon_area` and `triangle_properties` returned a negative area for clockwise points.

**Decided:**

- **The tool returns the absolute value of SymPy's area** in both branches, so the order the corners are listed in does
  not change the answer.
- **Orientation is not returned as a field.** Nothing asked for it, and the issue leaves it optional.

**Rejected:**

- **Self-intersecting polygons.** The issue names the shoelace value there as a separate question.
