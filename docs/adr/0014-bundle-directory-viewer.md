# Export as diffable directory with generated viewer and llms.txt

The OKF Bundle is a directory (`atlas-bundle/` with manifest, CODEMAP, AGENTS, skills, generated `llms.txt`, and single-file zero-dependency `viewer/index.html`). `llms.txt` is generated from entries plus Lean AGENTS, never hand-written.

**Considered Options**: opaque zip artifact vs. diffable directory with static viewer.
**Consequences**: bundles stay reviewable and maintenance stays near zero; no JS framework to keep alive.
