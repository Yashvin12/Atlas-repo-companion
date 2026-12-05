# Atlas

Atlas makes a repository navigable for humans and coding agents. It builds an
offline, deterministic Code Graph from tree-sitter, renders it as `CODEMAP.md`,
answers read-only graph queries through a local MCP Serve over stdio, and
enforces the result with Check. Slim keeps the root instruction file small by
relocating detail into Triggered Skills without deleting knowledge.

## Status

All five commands are implemented: `atlas build`, `atlas serve`, `atlas check`,
`atlas slim`, and `atlas export`.

Build, Serve, Check, and Export are offline and key-free. Slim's optional
Trigger phrasing may use an LLM, behind a cost cap.

## Requirements

- Python 3.13 (`>=3.13,<3.14`)
- `uv` (recommended)
- No API keys for the default workflow

## Setup

```sh
uv sync
uv run atlas --version
```

If you use a plain virtual environment instead:

```sh
python -m venv .venv
# activate it for your shell
python -m pip install -e . pytest==9.2.0
python -m pytest -q
```

Do not relax the `requires-python` pin to work around a local interpreter
mismatch; use Python 3.13 so CI, Docker, and the grammar wheels match.

## Commands

| Command | What it does |
| --- | --- |
| `atlas build [path]` | Build `.atlas/graph.json` plus Graph Shards and render `CODEMAP.md`. Offline and deterministic. |
| `atlas serve [path]` | Start the read-only Serve MCP server over stdio. |
| `atlas check [path]` | Fail on broken paths, stale signatures, broken skill triggers, or Drift. |
| `atlas slim [path]` | Relocate root-instruction detail into Triggered Skills to hold the Lean AGENTS budget. |
| `atlas export [path]` | Assemble `atlas-bundle/` with manifest, CODEMAP, Lean AGENTS, skills, `llms.txt`, and Viewer. |

`atlas --help` lists the commands, and `atlas <command> --help` shows the
options for one command.

## Slim

```sh
atlas slim [path] [--input AGENTS.md] [--no-llm] [--max-cost 1.00]
```

`path` defaults to `.`. `--input` (also accepted as `--source`) is a
repo-relative instruction file and defaults to `AGENTS.md`. The command
rewrites that file into a Lean AGENTS skeleton and writes one Triggered Skill
for every relocated block.

Slim guarantees:

- The root file has the fixed `Map`, `Commands`, and `Query first, then read`
  sections and stays at or below 60 lines / ~1,500 tokens.
- Every relocated block's content is preserved in `skills/<slug>/SKILL.md`. Each
  generated skill starts with a one-line `Trigger:`, the generated marker, and
  a back-pointer to the section's origin:

  ```md
  Trigger: when working on <section>.

  <!-- atlas-slim: generated -->
  Back-pointer: AGENTS.md#<anchor>

  <original block, unchanged>
  ```

  The back-pointer uses the input path, so a custom `--input` remains
  traceable.

- Existing user-authored skills are never overwritten or removed. Name
  collisions get deterministic suffixes (`architecture-2`, and so on). Running
  the same command again is idempotent.
- If `.atlas/graph.json` already exists and Slim changes the repository, Slim
  rebuilds the graph and `CODEMAP.md` so Check stays meaningful. It never
  creates the graph from scratch.
- The default workflow needs no keys and uses deterministic Trigger heuristics.
  If `ANTHROPIC_API_KEY` is set, Slim opts into Anthropic Messages API
  phrasing for the Trigger lines; set `ATLAS_SLIM_MODEL` to override the
  default model and `ATLAS_SLIM_BASE_URL` for a compatible endpoint. The
  request contains only the relocated heading and body and
  never supplies structural facts (topology, signatures, or call edges).
  `--no-llm` forces the heuristic path, bypasses the cost gate, and makes no
  network calls. A `TriggerPhraser` hook can also be injected programmatically;
  it may only propose the one-line Trigger and never rewrite block content.
- The default `--max-cost` is `1.00` USD. Before any optional phrasing call or
  write, Slim estimates input/output tokens and aborts with exit 1 if the
  estimate exceeds the cap. `--no-llm` bypasses that gate.
- Input paths must stay inside the repository; absolute paths and `..` are
  rejected. Missing or empty inputs, invalid cost caps, and budget aborts fail
  cleanly with an `atlas slim:` message and no traceback.

Typical flow:

```sh
uv run atlas build .
uv run atlas slim --no-llm .
uv run atlas export .
uv run atlas check .
```

`atlas check` requires an existing `.atlas/graph.json` and `CODEMAP.md`, so run
`atlas build` first. Check validates paths, signatures, generated skill
triggers, and Drift; Slim itself enforces the line and token budget.

## Export

```sh
atlas export [path]
```

`path` defaults to `.`. Export requires an existing `.atlas/graph.json`,
`CODEMAP.md`, and `AGENTS.md`; it fails cleanly if they are missing. It reads
the Code Graph and never rewrites it.

The generated bundle is a directory, never an archive:

```text
atlas-bundle/
  manifest.json
  CODEMAP.md
  AGENTS.md
  llms.txt
  skills/<name>/SKILL.md
  viewer/index.html
```

- `manifest.json` carries the bundle schema version, `bundle_version`,
  `atlas_version`, source SHA, graph hash, payload file count, and a
  `files` map of every payload path to its SHA-256. The manifest itself is not
  self-hashed.
- `llms.txt` is generated from the Lean AGENTS text and all CODEMAP Entries,
  with a pointer to the manifest. It is never hand-written.
- `viewer/index.html` is a single dependency-free HTML file that renders the
  repository topology and Entries offline. It has no backend and no external
  assets.
- Re-exporting replaces the previous bundle, so stale files cannot survive.
  All bundle text uses LF and contains no timestamps or absolute paths.

Export is deterministic: the same graph, AGENTS file, and skills tree produce
byte-identical bundle files. `atlas-bundle/` is ignored by `atlas build`, so a
following Check run does not pick up the exported copy.

## Testing

```sh
uv run pytest -q -rs
uv run python -m eval.freeze --verify
uv run python -m compileall -q atlas
```

Tests exercise the CLI process boundary, with focused Slim and Export tests
for content preservation, bundle hashes, `llms.txt`, and the offline Viewer.
The Eval Suite is frozen: do not edit its task list, fixtures, prompts, or
rubric to fit an implementation change.
See `eval/README.md` for the freeze policy and `python -m eval.freeze --verify`
for the integrity check.

## Layout

- `atlas/` - CLI, build, Serve, Check, Slim, and Export implementation.
- `eval/` - frozen Eval Suite and integrity guard.
- `tests/` - CLI-level tests plus focused Slim and Export tests.
- `skills/<name>/SKILL.md` - generated Triggered Skills from `atlas slim`.
- `atlas-bundle/` - generated by `atlas export`; never hand-edit.
- `.atlas/` and `CODEMAP.md` - generated by `atlas build`; never hand-edit.
- `docs/adr/` - locked architecture decisions.
- `AGENTS.md` - Lean AGENTS instructions for agents working in this repo.
- `GLOSSARY.md` - project vocabulary; use its terms without synonyms.
