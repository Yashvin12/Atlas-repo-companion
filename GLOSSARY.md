# Atlas — Agent-Ready Repo Companion

Companion for any repository that makes the codebase navigable for humans and coding agents via a checked-in code graph, lean agent instructions, and query tools.

## Language

**Atlas**:
The CLI + MCP server + GitHub Action + viewer system built in this repo.
_Avoid_: agent-ready companion (generic), repo companion

**Code Graph**:
Offline, deterministic structural model of a repository (files, symbols, calls, imports) produced by `atlas build` from tree-sitter, with no LLM inference.
_Avoid_: knowledge graph, semantic index

**CODEMAP**:
The checked-in Markdown rendering of the Code Graph (`CODEMAP.md`) with topology, entries, call-chains, signatures, and data-flow. Human-readable first, machine-queryable via `serve`.
_Avoid_: codemap (lowercase), code map

**Deterministic Build**:
Same repo SHA always yields byte-identical graph output. No network, no LLM, no timestamps in output.
_Avoid_: reproducible build (broader), stable build

**Opaque File**:
A file in a non-MVP language represented only as a file-level node with imports, without symbol or call detail. Explicitly marked as opaque.
_Avoid_: unsupported file, skipped file

**Lean AGENTS**:
A root `AGENTS.md` kept small by moving detail into triggered skills, with query-first guidance to use `serve` before grepping.
_Avoid_: slim AGENTS, root instructions

**Slim**:
The `atlas slim` relocation pass that rewrites a root instruction file into a Lean AGENTS plus one Triggered Skill per relocated block, preserving block content verbatim instead of summarising it.
_Avoid_: summarisation pass, compressor

**Triggered Skill**:
A detail document loaded only when its trigger condition matches, rather than always in context.
_Avoid_: sub-agent, plugin

**OKF Bundle**:
Our versioned export package (manifest + CODEMAP + Lean AGENTS + skills + viewer + llms.txt) defined by this project, informed by Google OKF v0.2 where useful.
_Avoid_: OKF v0.2 (external), export zip

**Serve**:
Read-only local MCP server over stdio that answers graph queries. Never writes files.
_Avoid_: server, MCP backend

**Check**:
Pure local validator plus thin GitHub Action wrapper that fails CI on broken paths, signatures, triggers, or drift.
_Avoid_: CI check (generic), linter

**Entry**:
A documented starting point for navigation (CLI command, HTTP route, public API export) listed by `list_entries`.
_Avoid_: entrypoint (single), main

**Drift**:
CODEMAP content older than the current HEAD graph hash, meaning the checked-in map no longer matches the code.
_Avoid_: staleness (generic), outdated

**Graph Shard**:
Overflow JSON beyond the CODEMAP cap, queried only via `serve`, never read directly by humans.
_Avoid_: shard (generic), chunk

**Eval Suite**:
Fixed per-repo navigation tasks run with Atlas versus grep-only, scored on accuracy plus steps and tokens.
_Avoid_: benchmark, test suite

**Bundle Manifest**:
Versioned `manifest.json` inside the OKF Bundle describing bundle version, source SHA, graph hash, and contained files.
_Avoid_: manifest (generic), config

**Viewer**:
Single-file dependency-free HTML page rendering bundle topology for humans, with no backend.
_Avoid_: dashboard, UI
