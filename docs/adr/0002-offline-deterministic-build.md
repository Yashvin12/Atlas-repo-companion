# Offline deterministic build with no LLM in facts

`atlas build` is 100% offline and deterministic: same repo SHA yields byte-identical output. It uses tree-sitter only, with no network and no LLM calls. LLMs may summarise in `slim`/`export` but never produce structural facts (topology, signatures, call-edges).

**Considered Options**: LLM-assisted extraction vs. pure static parsing.
**Consequences**: `check`/drift stays meaningful, build cost stays near $0, and hallucinations cannot corrupt the Code Graph.
