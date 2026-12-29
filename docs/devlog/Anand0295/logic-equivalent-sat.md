# Decide logic equivalence via SAT for >8-variable formulas (#405)

**Decided:** Replace `simplify_logic(expr) == simplify_logic(expr_b)` with `not satisfiable(sympy.Not(sympy.Equivalent(expr, expr_b)))` in `tools/builtin/logic.py`.

**Rejected:** Calling `simplify_logic(..., force=True)`, which scales poorly on larger formulas compared to the SAT solver already used by `tautology`.
