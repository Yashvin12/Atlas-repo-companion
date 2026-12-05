# Atlas Eval Suite (Frozen)

Offline, deterministic 30-task navigation suite (10 tasks per pinned repo) comparing Atlas (`CODEMAP.md` + read-only `atlas serve` MCP) against `grep_only` (`list_files` + `grep_search` + `read_file`), per ADR-0006, ADR-0011, and ADR-0017.

## Pinned Repository Slate (`eval/repos.json`)

| Repo | Upstream | Pinned SHA | `atlas build` Stats | `atlas check` |
| --- | --- | --- | --- | --- |
| `typer` | `fastapi/typer` | `ee53314c1a832640a440b857f74d3f886ca521d5` | 654 files, 2,501 symbols, 360 entries, 30 Graph Shards, 9 Opaque Files (`sha256:668af6bc0cb8b944795cbdc375bbf614793ab34603cbb319faddf685f2d7e6a6`) | exit 0 |
| `zod` | `colinhacks/zod` | `9758cb66f47e82328f80ca59974dad0707f9ed48` | 536 files, 1,335 symbols, 1,506 entries, 18 Graph Shards, 15 Opaque Files (`sha256:26d9b5f4f31ca3ed8987d28773cd9ec03b0fb43e93f2a9bf70763f3c7a59a397`) | exit 0 |
| `hono` | `honojs/hono` | `717dc17cb80bff270ddc557614fe3c3e1b916a1f` | 455 files, 797 symbols, 944 entries, 12 Graph Shards, 9 Opaque Files (`sha256:4da96f0e83d8c21965d18e73943e96031a273c9525d871e975daec1f0d554b91`) | exit 0 |

### ADR-0006 Fallback: `mkdocs-material` → `hono`

Inspection of `squidfunk/mkdocs-material` at SHA `bcc3f28764178139b4cee96b9fb0c2ccd9bf2bd2` failed `atlas build` (exit 1: `atlas build: CODEMAP.md cannot fit within the line/byte cap`) because its 15,241 files (including 14,347 `.svg` files) cause the Topology tree to exceed the 2,000-line / 60 KB `CODEMAP.md` cap.

Per [ADR-0006](../docs/adr/0006-demo-repo-slate.md), `hono` (`honojs/hono`) was selected over `click` because `typer` already vendors `_click` (`typer/_click/`), whereas `hono` contributes distinct TypeScript/JavaScript middleware, JSX, and router patterns.

## Frozen Artifacts & Governance

- `eval/repos.json` — pinned SHAs, build/check stats, and ADR-0006 fallback metrics.
- `eval/tasks.json` — 30 verified tasks (10 per repo) spanning `symbol`, `call_chain`, and `signature` categories.
- `eval/prompts.json` — fixed model (`claude-sonnet-4-20250514`), `max_steps: 15`, `temperature: 0`, and `atlas` / `grep_only` prompt templates requiring `{symbols, call_chain, signatures, files, explanation}` JSON output.
- `eval/rubric.json` — deterministic category scoring rules (`pass_threshold: 1.0`) and required scoreboard metrics (`accuracy`, `passed`, `steps`, `input_tokens`, `output_tokens`, `total_tokens`).
- `eval/FREEZE.json` — LF-normalized SHA-256 freeze record pinned from base commit `844c39b`.

Verify freeze integrity:

```sh
python -m eval.freeze --verify
```

Per ADR-0017, frozen suite files must not be edited to fit downstream implementations (`slim`, `export`). Any intentional change requires an explicit reviewed unfreeze (`status: "unfrozen"` with non-empty `unfreeze_reason` and `reviewed_by`) before re-freezing.
