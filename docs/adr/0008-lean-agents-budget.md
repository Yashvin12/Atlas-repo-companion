# Lean AGENTS budget with trigger headers

Root AGENTS.md targets at most 60 lines / ~1.5k tokens with fixed sections (map pointer, commands, query-first rule). Relocated detail lives in skills/<name>/SKILL.md behind a one-line Trigger header. Slim relocates, never deletes.

**Considered Options**: freeform shortening vs. fixed budget plus trigger contract.
**Consequences**: leanness is testable by `check`; agents can rely on trigger format.
