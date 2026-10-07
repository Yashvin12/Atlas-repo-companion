# Capped LLM spend with key-free core

Only `slim`/`export` may call public LLM APIs, behind a default `--max-cost` cap with abort and a `--no-llm` fallback that still passes `check`. Build, serve, and check never require keys.

**Considered Options**: unrestricted summarisation vs. capped spend with offline fallback.
**Consequences**: budget stays provable under ~$500 and CI stays key-free; summaries degrade gracefully offline.
