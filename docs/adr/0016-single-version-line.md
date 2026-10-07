# Single version line across CLI, Docker, and Action

One Python `atlas` package, one Dockerfile pinning Python plus grammars plus atlas, and one thin `atlas/check` Action pinned by SHA. No separate MCP versus CLI versions.

**Considered Options**: independent versioning per surface vs. lockstep release.
**Consequences**: removes skew bugs at the cost of releasing everything together.
