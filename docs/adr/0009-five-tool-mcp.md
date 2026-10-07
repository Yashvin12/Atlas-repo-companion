# Five-tool read-only MCP surface

Serve exposes exactly resolve_symbol, get_callers, get_callees, list_entries, and search_signatures. No writes, shell, or grep passthrough in v1.

**Considered Options**: broad query API vs. minimal navigation set.
**Consequences**: small surface is easier to test, secure, and demo; richer queries wait for v2.
