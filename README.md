# Atlas

**An offline, deterministic Code Graph, CODEMAP generator, and read-only MCP server for making repositories navigable to humans and coding agents.**

Atlas parses Python and TypeScript/JavaScript repositories with tree-sitter into a verifiable Code Graph (`.atlas/graph.json` + Graph Shards), renders a capped `CODEMAP.md`, exposes five read-only navigation tools over stdio MCP (`atlas serve`), enforces freshness in CI (`atlas check`), keeps `AGENTS.md` within a lean token budget (`atlas slim`), and packages everything into a self-contained OKF Bundle (`atlas export`).

---

## Features

- **Deterministic Code Graph (`atlas build`)** — Same commit SHA produces byte-identical output with no network calls, no LLM inference, no timestamps, and no absolute paths. Supports Python (`.py`, `.pyi`, `.pyw`) and TypeScript/JavaScript (`.ts`, `.mts`, `.cts`, `.tsx`, `.js`, `.jsx`, `.mjs`, `.cjs`); other languages are recorded cleanly as Opaque Files with import extraction.
- **Read-Only MCP Serve (`atlas serve`)** — Implements MCP stdio JSON-RPC 2.0 (`2024-11-05` through `2025-06-18`) with five read-only tools: `resolve_symbol`, `get_callers`, `get_callees`, `list_entries`, and `search_signatures`. Never writes files or shells out.
- **4-Gate CI Validator (`atlas check`)** — Verifies broken paths, stale signatures, skill triggers, and CODEMAP Drift locally or via the composite GitHub Action (`atlas/check/action.yml`).
- **Lean AGENTS Relocation (`atlas slim`)** — Rewrites an instruction file (`AGENTS.md` by default) to stay within 60 lines / ~1,500 tokens by relocating detail verbatim into Triggered Skills (`skills/<slug>/SKILL.md`).
- **OKF Bundle Export (`atlas export`)** — Produces a deterministic `atlas-bundle/` directory containing `manifest.json`, `CODEMAP.md`, `AGENTS.md`, `llms.txt`, skills, and a dependency-free offline HTML `viewer/index.html`.
- **Local Workbench UI (`atlas-ui`)** — Optional localhost FastAPI + React workbench (`127.0.0.1:8420`) for browsing the Code Map, Connections graph, Explorer, Health Checks, AI Setup, Evaluations, and Bundle Export.

## Architecture

```mermaid
flowchart LR
    Repo["Source Repository<br/>(Python, TS/JS, Opaque Files)"] -->|"atlas build"| Graph[".atlas/graph.json<br/>+ Graph Shards"]
    Repo -->|"atlas build"| Codemap["CODEMAP.md"]
    Graph -->|"atlas serve (stdio MCP)"| Agent["Coding Agent / IDE"]
    Graph -->|"atlas check"| Gate["4-Gate Validator<br/>(paths, signatures, triggers, drift)"]
    Agents["AGENTS.md"] -->|"atlas slim"| Lean["Lean AGENTS.md<br/>+ skills/*/SKILL.md"]
    Graph & Codemap & Lean -->|"atlas export"| Bundle["atlas-bundle/<br/>(manifest, llms.txt, viewer)"]
```

## Prerequisites

- **Python 3.13** (`>=3.13,<3.14`) — required so local runs match CI, Docker, and the pinned tree-sitter grammar wheels.
- **`uv`** (recommended) or `pip` + `venv`.
- **No API keys** are required for the core workflow (`build`, `serve`, `check`, `slim --no-llm`, `export`).

> [!IMPORTANT]
> Do not relax the `requires-python` pin (`>=3.13,<3.14`) in `pyproject.toml` to work around a local interpreter mismatch; deterministic builds rely on matching Python 3.13 and the pinned tree-sitter grammar versions.

## Quick Start

Install dependencies and verify the CLI with `uv`:

```sh
uv sync
uv run atlas --version
```

Or using a standard virtual environment:

```sh
python -m venv .venv
# Activate the virtual environment for your shell
python -m pip install -e . pytest==9.2.0
```

Run the standard offline workflow on any repository:

```sh
uv run atlas build .
uv run atlas slim --no-llm .
uv run atlas export .
uv run atlas check .
```

> [!TIP]
> `atlas check` requires an existing `.atlas/graph.json` and `CODEMAP.md`. Always run `atlas build` before running `atlas check` or `atlas export`.

## CLI Reference

| Command | Description |
| --- | --- |
| `atlas build [path]` | Build `.atlas/graph.json` plus Graph Shards and render `CODEMAP.md`. Offline and deterministic. |
| `atlas serve [path]` | Start the read-only Serve MCP server over stdio for Code Graph navigation queries. |
| `atlas check [path]` | Run the 4-gate validator over paths, signatures, skill triggers, and Drift. |
| `atlas slim [path]` | Relocate root-instruction detail into Triggered Skills to hold the Lean AGENTS budget. |
| `atlas export [path]` | Assemble the `atlas-bundle/` directory with `manifest.json`, `llms.txt`, and Viewer. |

Run `atlas --help` or `atlas <command> --help` for full option details.

### Read-Only MCP Serve (`atlas serve`)

`atlas serve` reads `.atlas/graph.json` and `.atlas/shards/` over stdio using newline-delimited JSON-RPC 2.0 and exposes five read-only tools:

| Tool | Purpose | Key Arguments |
| --- | --- | --- |
| `resolve_symbol` | Resolve a symbol ID, qualified name, or bare name. | `query` |
| `get_callers` | List callers breadth-first across the Code Graph. | `symbol`, `depth` (`1`–`3`, default `1`) |
| `get_callees` | List callees breadth-first across the Code Graph. | `symbol`, `depth` (`1`–`3`, default `1`) |
| `list_entries` | List documented Entries (CLI, Routes, Exports) by kind. | — |
| `search_signatures` | Search rendered signatures by case-sensitive substring or prefix. | `query`, `mode` (`substring` \| `prefix`) |

Example MCP configuration (also illustrated in [`opencode.jsonc`](opencode.jsonc)):

```json
{
  "mcp": {
    "atlas": {
      "type": "local",
      "command": ["python", "-m", "atlas", "serve"],
      "enabled": true
    }
  }
}
```

### Lean AGENTS (`atlas slim`)

```sh
atlas slim [path] [--input AGENTS.md] [--no-llm] [--max-cost 1.00]
```

`atlas slim` keeps the root instruction file (`--input` / `--source`, relative to the repository) concise while preserving every word of relocated content:

- Enforces the fixed `Map`, `Commands`, and `Query first, then read` sections within **60 lines / ~1,500 tokens**.
- Moves extra sections verbatim into `skills/<slug>/SKILL.md` with a one-line `Trigger:` header, `<!-- atlas-slim: generated -->` marker, and `Back-pointer: <input>#<anchor>`.
- Never overwrites user-authored skills (collisions receive deterministic suffixes such as `architecture-2`) and is idempotent across repeated runs.
- Rebuilds `.atlas/graph.json` and `CODEMAP.md` automatically if `.atlas/graph.json` already exists and Slim modifies tracked files.
- Uses deterministic Trigger heuristics by default. Setting `ANTHROPIC_API_KEY` enables optional Anthropic Messages API Trigger phrasing (configurable via `ATLAS_SLIM_MODEL` and `ATLAS_SLIM_BASE_URL`), strictly capped by `--max-cost` (default `1.00` USD) before any network call. Pass `--no-llm` to force the offline heuristic path and bypass the cost gate.

### OKF Bundle (`atlas export`)

```sh
atlas export [path]
```

Reads the built Code Graph (without modifying it) and writes a clean, deterministic directory at `atlas-bundle/`:

```text
atlas-bundle/
  manifest.json        # Bundle schema, versions, source SHA, graph hash, and file SHA-256 map
  CODEMAP.md           # Rendered repository CODEMAP
  AGENTS.md            # Lean AGENTS instructions
  llms.txt             # Generated from Lean AGENTS and all CODEMAP Entries
  skills/<name>/SKILL.md
  viewer/index.html    # Single-file, dependency-free offline topology & Entry viewer
```

All exported text files use LF line endings and contain no timestamps or absolute paths. Re-running `atlas export` replaces the previous bundle directory cleanly, and `atlas build` ignores `atlas-bundle/` so subsequent `atlas check` runs remain unaffected.

## Local Workbench UI (`atlas-ui`)

Atlas includes an optional browser-based workbench served locally over FastAPI and React:

```sh
uv sync --extra ui
uv run atlas-ui .
```

Or with `pip`:

```sh
python -m pip install -e ".[ui]"
atlas-ui . --host 127.0.0.1 --port 8420
```

Options: `--no-browser` (skip opening a browser tab), `--no-build` (skip running `atlas build` on startup), `--host`, `--port`, and `--log-level`. The workbench provides views for Overview, Code Map, Connections, Explorer, Health Checks, AI Setup, Evaluations, and Export.

## CI & Docker

### GitHub Actions

Use the composite action in [`atlas/check/action.yml`](atlas/check/action.yml) to fail CI on broken paths, stale signatures, broken skill triggers, or CODEMAP Drift:

```yaml
- uses: ./atlas/check
  with:
    path: .
```

### Docker

The [`Dockerfile`](Dockerfile) builds an offline image on `python:3.13-slim` using hash-pinned dependencies from [`requirements.lock`](requirements.lock) and pinned tree-sitter grammars:

```sh
docker build -t atlas .
docker run --rm -v "$(pwd):/workspace" -w /workspace atlas check .
```

## Testing & Eval Suite

Run the test suite, Eval Suite freeze integrity check, and bytecode compilation check:

```sh
uv run pytest -q -rs
uv run python -m eval.freeze --verify
uv run python -m compileall -q atlas
```

> [!NOTE]
> The 30-task **Eval Suite** (`eval/`, pinned across `typer`, `zod`, and `hono` in [`eval/repos.json`](eval/repos.json)) is frozen under [`eval/FREEZE.json`](eval/FREEZE.json). See [`eval/README.md`](eval/README.md) for governance and integrity verification details.

## Repository Layout

| Path | Purpose |
| --- | --- |
| `atlas/` | Core CLI, Code Graph builder, MCP `serve`, 4-gate `check`, `slim`, `export`, and `ui` bridge. |
| `frontend/` | React + TypeScript + Vite source for the `atlas-ui` workbench. |
| `eval/` | Frozen 30-task navigation Eval Suite, runner, scoring, and freeze guard. |
| `tests/` | CLI boundary, packaging, UI, Slim, Export, Serve, Check, and Build tests. |
| `docs/adr/` | 17 locked Architecture Decision Records (`0001`–`0017`). |
| `docs/agents/` | Issue tracker, triage labels, and domain conventions. |
| `AGENTS.md` | Lean AGENTS guidance for coding agents working in this repository. |
| `GLOSSARY.md` | Ubiquitous domain vocabulary used across code and documentation. |
