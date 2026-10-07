# Capped layered CODEMAP with shards

CODEMAP.md always carries topology, entries, and signatures; call-chains stop at depth 3 and data-flow is intra-file only. Hard cap is ~2,000 lines / ~60KB, with overflow in sharded JSON served via MCP, never appended to Markdown.

**Considered Options**: unbounded complete map vs. bounded human map plus machine shards.
**Consequences**: CODEMAP stays reviewable and diffable; deep queries must go through `serve`.
