# Fall back to unknown for unusable package versions

**Decided:** Check the manifest shape and version string where both the CLI and the configuration updater read them. A missing or unusable value already has a shared fallback.

**Rejected:** Converting arbitrary JSON values to strings can turn null into a displayed version and make the updater compare a made-up release name.
