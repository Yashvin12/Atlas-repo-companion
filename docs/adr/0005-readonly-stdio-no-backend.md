# Read-only stdio MCP, no hosted backend

`atlas serve` is a read-only local MCP server over stdio with graph queries only and no file writes. `atlas check` is a pure local validator with a thin GitHub Action wrapper. No hosted service, database, or auth in scope.

**Considered Options**: hosted query service with auth vs. local stdio tool.
**Consequences**: Docker story stays trivial and budget stays under ~$500; remote or multi-tenant use is explicitly out of scope.
