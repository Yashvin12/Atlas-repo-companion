# Four hard check gates

Check fails CI only on broken file paths, stale signatures, broken skill triggers, and drift (CODEMAP hash behind HEAD graph hash). Everything else warns or stays out of scope.

**Considered Options**: opinionated quality gates vs. narrow correctness gates.
**Consequences**: CI stays fast, deterministic, and LLM-free; style and coverage debates stay out of v1.
