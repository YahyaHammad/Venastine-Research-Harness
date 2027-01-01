# Check host support in plugin process tests

**Decided:** Mark tests that start a plugin tool or MCP server in process mode, including the marketplace checks that launch them. On Linux the runner requires x86_64 and Landlock. The tests also check that the platform probe accepts Linux x86_64. On other systems the runner can start without Linux confinement, so only tests of the Linux restrictions need `needs_walls`.

**Rejected:** Skipping on a refusal would hide a broken runner after the host check passed. Skipping whole files would also lose checks that stop before a process starts.
