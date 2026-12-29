# Add --version flag reading package.json version (#374)

**Decided:** Add `action="version"` using `config_update.package_version()` in `main.py` `build_parser()` and ignore `"version"` alongside `"help"` in `_alone()`.

**Rejected:** Reading `pyproject.toml` so shipped npm installs report the same version as source checkouts.
