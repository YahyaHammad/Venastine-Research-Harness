# Wait for a container route before creating the workspace

**Decided** to create the workspace after the route check and before the container launch. A request refused for a missing runtime now leaves the filesystem alone.

**Rejected** removing the directory after refusal. The caller may already own it.
