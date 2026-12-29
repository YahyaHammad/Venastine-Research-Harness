# Unify slash-command whitespace and case parsing (#421)

**Decided:** Add `parse_slash_command()` in `core/commands.py` and use it in `CommandRegistry.dispatch()`, `cli_commands`, and `tui/app.py` with canonical alias lookup in `_refused_while_waiting()`.

**Rejected:** Duplicating strip/case logic in each caller.
