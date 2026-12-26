# httpx2 is a declared dependency

2026-12-27

**Decided:** `requirements.txt` lists `httpx2>=2.12.0,<3`. `core/client.py` and `tools/builtin/_net_common.py` import it
themselves, as do seven test files, but it only arrived with anthropic, openai and mcp. An update that moved those off it
would have left the harness without it, with nothing in `requirements.txt` to explain why.

- **A floor and a ceiling, not an exact pin.** That is this file's rule for a package other dependencies also need
  (`cryptography`, `PyJWT`). anthropic, openai and mcp each state a range, and an exact pin would clash with the next one
  to raise its floor.
- **The floor is 2.12.0.** openai 3.45.0 already requires it, so a lower one could not be installed. It is also the first
  release with no known advisory.
- **The ceiling is below 3**, as in anthropic and openai, so a major version is a deliberate step.

**Rejected:**

- **Leaving it to the SDKs.** The notices already said that it was imported directly and supplied by others. Nothing in
  the devlog or the roadmap gives a reason for not declaring it.
- **An exact pin, as `httpx` has.** It would stop a minor release from changing something between two CI runs, but every
  SDK update could then need this line changed too.
- **Declaring SQLAlchemy as well.** It is in the same position through SQLModel, and was left out to keep this change to
  one package. The notices still say so.

**Measured** on Python 3.12: `requirements.txt` resolves to the same packages and versions with and without the line. The
tests that use `httpx2` pass on 2.12.0 and on 2.18.2, the newest release.
