# Return 0 for negative or non-integer x in discrete distribution_pdf (#406)

**Decided:** Guard negative and non-integer float inputs before `sstats.density(dist)(x_arg)` for `binomial` and `poisson` in `tools/builtin/probability_stats.py` and return `sympy.Integer(0)`.

**Rejected:** Only filtering `x < 0`, because SymPy still evaluates `gamma(k + 1)` at fractional values like `2.5`.
