# Fixed on-disk layout without timestamps or absolute paths

Machine truth lives in `.atlas/graph.json` plus `shards/*.json`; humans read `CODEMAP.md` at root and skills live in `skills/<name>/SKILL.md`. No output contains timestamps or absolute paths.

**Considered Options**: hidden store plus root rendering vs. single-file output.
**Consequences**: every command shares one layout; outputs stay deterministic and diffable.
