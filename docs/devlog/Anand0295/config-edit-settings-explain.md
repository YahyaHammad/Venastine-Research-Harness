# Report settings.json overrides independently of env vars in explain() (#410)

**Decided:** Evaluate `if row.settings_key:` independently of `if row.environment_variable:` in `config_edit.explain()` and format `settings.json {row.settings_key}` in `_settings_tier_lines()`.

**Rejected:** Keeping `elif row.outranked_by:`, which hides `settings.json default_model` whenever a key also has an env var.
