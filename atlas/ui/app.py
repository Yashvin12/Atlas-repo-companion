"""FastAPI local bridge for the Atlas Dashboard & Workbench.

Reuses existing Atlas modules (`ServeGraph`, `load_graph`, `run_build`,
`check_repository`, `slim_repository`, `preview_slim`, `export_repository`)
offline on `127.0.0.1` without altering CLI or stdio MCP contracts.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import re
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from atlas import __version__
from atlas.build import run_build
from atlas.check import check_repository
from atlas.codemap import MAX_CODEMAP_BYTES, MAX_CODEMAP_LINES
from atlas.export import BUNDLE_DIR, ExportError, export_repository
from atlas.graph import ENTRY_KINDS, MAX_CALL_DEPTH
from atlas.serve import GraphLoadError, ServeGraph, load_graph
from atlas.slim import (
    DEFAULT_MAX_COST_USD,
    FIXED_HEADINGS,
    FIXED_SECTIONS,
    GENERATED_MARKER,
    LEAN_AGENTS_MAX_LINES,
    LEAN_AGENTS_MAX_TOKENS,
    SlimBudgetError,
    SlimError,
    estimate_tokens,
    init_lean_agents,
    preview_slim,
    slim_repository,
)
from atlas.slim_llm import (
    DEFAULT_MODEL as DEFAULT_SLIM_LLM_MODEL,
    SlimLLMError,
    trigger_phraser_from_environment,
)
from atlas.ui.security import (
    PathSecurityError,
    is_local_host_header,
    read_source_slice,
)
from eval.freeze import DEFAULT_EVAL_DIR, verify_freeze
from eval.models import DEFAULT_GEMINI_MODEL, DEFAULT_GROQ_MODEL, create_model_client
from eval.runner import run_live_comparison

DIST_DIR = Path(__file__).resolve().parent / "dist"
_SHARD_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_CODEMAP_SECTIONS = (
    "Topology",
    "Entries",
    "Call chains",
    "Signatures",
    "Data flow (intra-file)",
    "Opaque files",
)


class SlimActionRequest(BaseModel):
    input_path: str = "AGENTS.md"
    no_llm: bool = True
    max_cost_usd: float = DEFAULT_MAX_COST_USD


class EvalCompareRequest(BaseModel):
    question: str
    provider: Literal["gemini", "groq", "anthropic", "openai"] = "gemini"
    model_id: str = DEFAULT_GEMINI_MODEL
    api_key: str | None = None
    modes: Literal["atlas", "grep_only", "both"] = "atlas"
    max_steps: int = 6
    scope: str | None = None


class _State:
    """Holds the active repository root and lazily loaded Code Graph."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.graph: dict | None = None
        self.serve_graph: ServeGraph | None = None
        self.warnings: list[str] = []
        self.load_error: str | None = None
        self.reload()

    def reload(self) -> None:
        try:
            graph, warnings = load_graph(self.root)
        except GraphLoadError as exc:
            self.graph = None
            self.serve_graph = None
            self.warnings = []
            self.load_error = str(exc)
            return
        self.graph = graph
        self.serve_graph = ServeGraph(graph)
        self.warnings = warnings
        self.load_error = None


def _require_graph(state: _State) -> tuple[dict, ServeGraph]:
    if state.graph is None or state.serve_graph is None:
        raise HTTPException(
            status_code=409,
            detail=state.load_error or "Code Graph not built; run atlas build first.",
        )
    return state.graph, state.serve_graph


def _codemap_stats(root: Path) -> dict[str, Any]:
    codemap_path = root / "CODEMAP.md"
    if not codemap_path.is_file():
        return {
            "exists": False,
            "lines": 0,
            "max_lines": MAX_CODEMAP_LINES,
            "bytes": 0,
            "max_bytes": MAX_CODEMAP_BYTES,
        }
    raw = codemap_path.read_bytes()
    text = raw.decode("utf-8", errors="replace")
    return {
        "exists": True,
        "lines": len(text.splitlines()),
        "max_lines": MAX_CODEMAP_LINES,
        "bytes": len(raw),
        "max_bytes": MAX_CODEMAP_BYTES,
    }


def _parse_skills(root: Path) -> list[dict[str, Any]]:
    skills_dir = root / "skills"
    if not skills_dir.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for skill_file in sorted(skills_dir.glob("*/SKILL.md")):
        rel = skill_file.relative_to(root).as_posix()
        raw = skill_file.read_text(encoding="utf-8", errors="replace")
        lines = raw.splitlines()
        first = lines[0] if lines else ""
        trigger = (
            first[len("Trigger:") :].strip()
            if first.startswith("Trigger:")
            else ""
        )
        has_trigger = first.startswith("Trigger:") and bool(trigger)
        generated = GENERATED_MARKER in raw
        back_pointer = None
        for line in lines[1:8]:
            if line.startswith("Back-pointer:"):
                back_pointer = line[len("Back-pointer:") :].strip()
                break
        items.append(
            {
                "name": skill_file.parent.name,
                "path": rel,
                "trigger": trigger,
                "has_trigger": has_trigger,
                "generated": generated,
                "back_pointer": back_pointer,
                "lines": len(lines),
                "tokens": estimate_tokens(raw),
                "content": raw,
                "raw": raw,
            }
        )
    return items


def _slim_llm_status() -> dict[str, Any]:
    configured = bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())
    model = os.environ.get("ATLAS_SLIM_MODEL", "").strip() or DEFAULT_SLIM_LLM_MODEL
    return {
        "llm_configured": configured,
        "llm_model": model,
        "default_max_cost_usd": DEFAULT_MAX_COST_USD,
    }


def _agents_summary(root: Path) -> dict[str, Any]:
    agents_path = root / "AGENTS.md"
    skills = _parse_skills(root)
    generated_count = sum(1 for item in skills if item["generated"])
    user_count = len(skills) - generated_count
    llm_info = _slim_llm_status()

    if not agents_path.is_file():
        return {
            "exists": False,
            "lines": 0,
            "max_lines": LEAN_AGENTS_MAX_LINES,
            "estimated_tokens": 0,
            "max_tokens": LEAN_AGENTS_MAX_TOKENS,
            "within_budget": False,
            "fixed_sections": {
                FIXED_HEADINGS[key]: False for key in FIXED_SECTIONS
            },
            "skills_total": len(skills),
            "skills_generated": generated_count,
            "skills_user": user_count,
            "content": "",
            "skills": skills,
            **llm_info,
        }

    text = agents_path.read_text(encoding="utf-8", errors="replace")
    lines = len(text.splitlines())
    tokens = estimate_tokens(text)
    lower = text.lower()
    fixed = {
        FIXED_HEADINGS[key]: f"## {FIXED_HEADINGS[key].lower()}" in lower
        for key in FIXED_SECTIONS
    }
    return {
        "exists": True,
        "lines": lines,
        "max_lines": LEAN_AGENTS_MAX_LINES,
        "estimated_tokens": tokens,
        "max_tokens": LEAN_AGENTS_MAX_TOKENS,
        "within_budget": (
            lines <= LEAN_AGENTS_MAX_LINES and tokens <= LEAN_AGENTS_MAX_TOKENS
        ),
        "fixed_sections": fixed,
        "skills_total": len(skills),
        "skills_generated": generated_count,
        "skills_user": user_count,
        "content": text,
        "skills": skills,
        **llm_info,
    }


def _bundle_status(root: Path, expected_graph_hash: str | None) -> dict[str, Any]:
    bundle_dir = root / BUNDLE_DIR
    manifest_path = bundle_dir / "manifest.json"
    if not bundle_dir.is_dir() or not manifest_path.is_file():
        return {
            "exists": bundle_dir.is_dir(),
            "valid_manifest": False,
            "matches_graph_hash": False,
            "file_count": 0,
            "manifest": None,
            "verified_files": [],
            "llms_txt": None,
            "viewer_exists": (bundle_dir / "viewer" / "index.html").is_file(),
        }

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {
            "exists": True,
            "valid_manifest": False,
            "matches_graph_hash": False,
            "file_count": 0,
            "manifest": None,
            "verified_files": [],
            "llms_txt": None,
            "viewer_exists": (bundle_dir / "viewer" / "index.html").is_file(),
        }

    files_map = manifest.get("files") if isinstance(manifest.get("files"), dict) else {}
    verified: list[dict[str, Any]] = []
    all_ok = bool(files_map)
    for rel, recorded_sha in sorted(files_map.items()):
        target = bundle_dir / rel
        if not target.is_file():
            all_ok = False
            verified.append(
                {
                    "path": rel,
                    "expected_sha256": recorded_sha,
                    "recorded_sha256": recorded_sha,
                    "actual_sha256": None,
                    "verified": False,
                    "ok": False,
                    "missing": True,
                    "size_bytes": 0,
                }
            )
            continue
        raw_bytes = target.read_bytes()
        actual_sha = f"sha256:{hashlib.sha256(raw_bytes).hexdigest()}"
        ok = actual_sha == recorded_sha
        if not ok:
            all_ok = False
        verified.append(
            {
                "path": rel,
                "expected_sha256": recorded_sha,
                "recorded_sha256": recorded_sha,
                "actual_sha256": actual_sha,
                "verified": ok,
                "ok": ok,
                "missing": False,
                "size_bytes": len(raw_bytes),
            }
        )

    llms_path = bundle_dir / "llms.txt"
    llms_txt = (
        llms_path.read_text(encoding="utf-8", errors="replace")
        if llms_path.is_file()
        else None
    )
    return {
        "exists": True,
        "valid_manifest": all_ok,
        "matches_graph_hash": (
            expected_graph_hash is not None
            and manifest.get("graph_hash") == expected_graph_hash
        ),
        "file_count": len(files_map),
        "manifest": manifest,
        "verified_files": verified,
        "llms_txt": llms_txt,
        "viewer_exists": (bundle_dir / "viewer" / "index.html").is_file(),
    }


def _overview_payload(state: _State) -> dict[str, Any]:
    root = state.root
    codemap = _codemap_stats(root)
    agents = _agents_summary(root)
    check = check_repository(root, include_drift_always=True)

    if state.graph is None or state.serve_graph is None:
        bundle = _bundle_status(root, None)
        return {
            "repo_name": root.name,
            "atlas_version": __version__,
            "built": False,
            "load_error": state.load_error,
            "warnings": [],
            "source_sha": None,
            "graph_hash": None,
            "schema_version": None,
            "counts": None,
            "languages": [],
            "unparseable_files": [],
            "shards": [],
            "codemap": codemap,
            "agents": {k: v for k, v in agents.items() if k not in ("content", "skills")},
            "bundle": {
                "exists": bundle["exists"],
                "valid_manifest": bundle["valid_manifest"],
                "matches_graph_hash": bundle["matches_graph_hash"],
                "file_count": bundle["file_count"],
                "viewer_exists": bundle["viewer_exists"],
            },
            "check": check,
        }

    graph = state.graph
    serve = state.serve_graph
    files = graph.get("files", [])
    symbols = serve.symbols
    entries = serve.entries
    edges = graph.get("edges", [])
    data_flow = graph.get("data_flow", [])

    lang_map: dict[str, dict[str, Any]] = {}
    unparseable: list[dict[str, Any]] = []
    opaque_count = 0
    for f in files:
        lang = f.get("language") or "unknown"
        bucket = lang_map.setdefault(
            lang,
            {"language": lang, "files": 0, "opaque": 0, "unparseable": 0, "symbols": 0},
        )
        bucket["files"] += 1
        bucket["symbols"] += len(f.get("symbols", []))
        if f.get("opaque"):
            opaque_count += 1
            bucket["opaque"] += 1
        if f.get("unparseable"):
            bucket["unparseable"] += 1
            unparseable.append(
                {
                    "path": f.get("path"),
                    "language": lang,
                    "reason": f.get("reason") or "parse_error",
                }
            )

    sym_by_kind: dict[str, int] = {"function": 0, "class": 0, "method": 0}
    exported_count = 0
    for sym in symbols:
        kind = sym.get("kind", "")
        sym_by_kind[kind] = sym_by_kind.get(kind, 0) + 1
        if sym.get("exported"):
            exported_count += 1

    entries_by_kind: dict[str, int] = {k: 0 for k in ENTRY_KINDS}
    for entry in entries:
        kind = entry.get("kind", "")
        entries_by_kind[kind] = entries_by_kind.get(kind, 0) + 1

    edges_by_kind: dict[str, int] = {"defines": 0, "imports": 0, "calls": 0}
    for edge in edges:
        kind = edge.get("kind", "")
        edges_by_kind[kind] = edges_by_kind.get(kind, 0) + 1

    bundle = _bundle_status(root, graph.get("graph_hash"))
    return {
        "repo_name": root.name,
        "atlas_version": graph.get("atlas_version", __version__),
        "built": True,
        "load_error": None,
        "warnings": state.warnings,
        "source_sha": graph.get("source_sha"),
        "graph_hash": graph.get("graph_hash"),
        "schema_version": graph.get("schema_version"),
        "counts": {
            "files_total": len(files),
            "files_parsed": len(files) - opaque_count,
            "files_opaque": opaque_count,
            "files_unparseable": len(unparseable),
            "symbols_total": len(symbols),
            "symbols_by_kind": sym_by_kind,
            "symbols_exported": exported_count,
            "entries_total": len(entries),
            "entries_by_kind": entries_by_kind,
            "edges_total": len(edges),
            "edges_by_kind": edges_by_kind,
            "data_flow_total": len(data_flow),
            "shards_count": len(graph.get("shards", [])),
        },
        "languages": sorted(
            lang_map.values(), key=lambda item: (-item["files"], item["language"])
        ),
        "unparseable_files": unparseable,
        "shards": graph.get("shards", []),
        "codemap": codemap,
        "agents": {k: v for k, v in agents.items() if k not in ("content", "skills")},
        "bundle": {
            "exists": bundle["exists"],
            "valid_manifest": bundle["valid_manifest"],
            "matches_graph_hash": bundle["matches_graph_hash"],
            "file_count": bundle["file_count"],
            "viewer_exists": bundle["viewer_exists"],
        },
        "check": check,
    }


def create_app(repo_root: Path | str, *, dist_dir: Path | None = None) -> FastAPI:
    """Create the FastAPI application bound to one repository root."""

    root = Path(repo_root).resolve()
    state = _State(root)
    static_dir = dist_dir if dist_dir is not None else DIST_DIR

    app = FastAPI(title="Atlas Workbench API", version=__version__)

    @app.middleware("http")
    async def _localhost_guard(request: Request, call_next):
        if not is_local_host_header(request.headers.get("host")):
            return JSONResponse({"detail": "Forbidden host"}, status_code=403)
        return await call_next(request)

    @app.get("/api/overview")
    def api_overview() -> dict[str, Any]:
        return _overview_payload(state)

    @app.get("/api/files")
    def api_files() -> dict[str, Any]:
        graph, serve = _require_graph(state)
        flow_counts: dict[str, int] = {}
        for row in graph.get("data_flow", []):
            p = row.get("path", "")
            flow_counts[p] = flow_counts.get(p, 0) + 1
        entry_counts: dict[str, int] = {}
        for entry in serve.entries:
            p = entry.get("path", "")
            entry_counts[p] = entry_counts.get(p, 0) + 1
        items = []
        for record in graph.get("files", []):
            imports = record.get("imports", [])
            file_path = record.get("path", "")
            items.append(
                {
                    "id": record.get("id"),
                    "path": file_path,
                    "language": record.get("language"),
                    "opaque": bool(record.get("opaque")),
                    "unparseable": bool(record.get("unparseable")),
                    "reason": record.get("reason"),
                    "lines": record.get("lines", 0),
                    "symbol_count": len(record.get("symbols", [])),
                    "import_count": len(imports),
                    "resolved_import_count": sum(
                        1 for imp in imports if imp.get("resolved")
                    ),
                    "entry_count": entry_counts.get(file_path, 0),
                    "data_flow_count": flow_counts.get(file_path, 0),
                }
            )
        return {"count": len(items), "files": items}

    @app.get("/api/file")
    def api_file_detail(path: str = Query(..., min_length=1)) -> dict[str, Any]:
        graph, serve = _require_graph(state)
        file_rec = next(
            (f for f in graph.get("files", []) if f.get("path") == path), None
        )
        if file_rec is None:
            raise HTTPException(status_code=404, detail=f"File not in graph: {path}")
        file_symbols = [
            sym for sym in serve.symbols if sym.get("path") == path
        ]
        file_entries = [
            entry for entry in serve.entries if entry.get("path") == path
        ]
        file_flow = [
            row for row in graph.get("data_flow", []) if row.get("path") == path
        ]
        return {
            "file": file_rec,
            "symbols": file_symbols,
            "entries": file_entries,
            "data_flow": file_flow,
        }

    @app.get("/api/source")
    def api_source(
        path: str = Query(..., min_length=1),
        start_line: int = Query(1, ge=1),
        end_line: int | None = Query(250, ge=1),
    ) -> dict[str, Any]:
        try:
            return read_source_slice(
                state.root, path, start_line=start_line, end_line=end_line
            )
        except PathSecurityError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (IsADirectoryError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/graph/imports")
    def api_import_graph(
        prefix: str = Query(""),
        include_external: bool = Query(False),
    ) -> dict[str, Any]:
        graph, _ = _require_graph(state)
        files = graph.get("files", [])
        matching_files = {
            f["path"]: f
            for f in files
            if not prefix or f["path"].startswith(prefix)
        }
        nodes: dict[str, dict[str, Any]] = {}
        edges: list[dict[str, Any]] = []

        for path, f in matching_files.items():
            nodes[f["id"]] = {
                "id": f["id"],
                "path": path,
                "label": path.rsplit("/", 1)[-1],
                "language": f.get("language"),
                "opaque": bool(f.get("opaque")),
                "unparseable": bool(f.get("unparseable")),
                "lines": f.get("lines", 0),
                "symbol_count": len(f.get("symbols", [])),
                "external": False,
            }

        for path, f in matching_files.items():
            for imp in f.get("imports", []):
                resolved = imp.get("resolved")
                if resolved:
                    target_path = resolved.removeprefix("file:")
                    if resolved not in nodes:
                        target_rec = next(
                            (item for item in files if item["id"] == resolved), None
                        )
                        if target_rec is None:
                            continue
                        nodes[resolved] = {
                            "id": resolved,
                            "path": target_path,
                            "label": target_path.rsplit("/", 1)[-1],
                            "language": target_rec.get("language"),
                            "opaque": bool(target_rec.get("opaque")),
                            "unparseable": bool(target_rec.get("unparseable")),
                            "lines": target_rec.get("lines", 0),
                            "symbol_count": len(target_rec.get("symbols", [])),
                            "external": False,
                        }
                    edges.append(
                        {
                            "from": f["id"],
                            "to": resolved,
                            "line": imp.get("line", 0),
                            "module": imp.get("module"),
                            "external": False,
                        }
                    )
                elif include_external:
                    ext_id = f"module:{imp.get('module')}"
                    if ext_id not in nodes:
                        nodes[ext_id] = {
                            "id": ext_id,
                            "path": imp.get("module"),
                            "label": imp.get("module"),
                            "language": None,
                            "opaque": False,
                            "unparseable": False,
                            "lines": 0,
                            "symbol_count": 0,
                            "external": True,
                        }
                    edges.append(
                        {
                            "from": f["id"],
                            "to": ext_id,
                            "line": imp.get("line", 0),
                            "module": imp.get("module"),
                            "external": True,
                        }
                    )

        return {
            "prefix": prefix,
            "include_external": include_external,
            "nodes": sorted(nodes.values(), key=lambda n: n["id"]),
            "edges": edges,
        }

    def _rpc_envelope(tool: str, arguments: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "request": {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": tool, "arguments": arguments},
            },
            "response": {
                "jsonrpc": "2.0",
                "id": 1,
                "result": {
                    "isError": False,
                    "structuredContent": payload,
                },
            },
        }

    @app.get("/api/serve/entries")
    def api_serve_entries(include_rpc: bool = Query(False)) -> dict[str, Any]:
        _, serve = _require_graph(state)
        payload = serve.list_entries()
        if include_rpc:
            return {"data": payload, "rpc": _rpc_envelope("list_entries", {}, payload)}
        return payload

    @app.get("/api/serve/resolve")
    def api_serve_resolve(
        query: str = Query(..., min_length=1),
        include_rpc: bool = Query(False),
    ) -> dict[str, Any]:
        _, serve = _require_graph(state)
        payload = serve.resolve(query)
        if include_rpc:
            return {
                "data": payload,
                "rpc": _rpc_envelope("resolve_symbol", {"query": query}, payload),
            }
        return payload

    @app.get("/api/serve/callers")
    def api_serve_callers(
        symbol: str = Query(..., min_length=1),
        depth: int = Query(1, ge=1, le=MAX_CALL_DEPTH),
        include_rpc: bool = Query(False),
    ) -> dict[str, Any]:
        _, serve = _require_graph(state)
        payload = serve.traverse(symbol, "callers", depth)
        if include_rpc:
            return {
                "data": payload,
                "rpc": _rpc_envelope(
                    "get_callers", {"symbol": symbol, "depth": depth}, payload
                ),
            }
        return payload

    @app.get("/api/serve/callees")
    def api_serve_callees(
        symbol: str = Query(..., min_length=1),
        depth: int = Query(1, ge=1, le=MAX_CALL_DEPTH),
        include_rpc: bool = Query(False),
    ) -> dict[str, Any]:
        _, serve = _require_graph(state)
        payload = serve.traverse(symbol, "callees", depth)
        if include_rpc:
            return {
                "data": payload,
                "rpc": _rpc_envelope(
                    "get_callees", {"symbol": symbol, "depth": depth}, payload
                ),
            }
        return payload

    @app.get("/api/serve/neighborhood")
    def api_serve_neighborhood(
        symbol: str = Query(..., min_length=1),
        depth: int = Query(2, ge=1, le=MAX_CALL_DEPTH),
    ) -> dict[str, Any]:
        _, serve = _require_graph(state)
        callees = serve.traverse(symbol, "callees", depth)
        if not callees["found"]:
            return {
                **callees,
                "caller_edges": [],
                "callee_edges": [],
            }
        callers = serve.traverse(callees["symbol"]["id"], "callers", depth)
        nodes_by_id: dict[str, dict[str, Any]] = {}
        for node in callers["nodes"]:
            nodes_by_id[node["id"]] = {
                **node,
                "role": "root" if node["depth"] == 0 else "caller",
                "hop": -node["depth"],
            }
        for node in callees["nodes"]:
            if node["id"] not in nodes_by_id:
                nodes_by_id[node["id"]] = {
                    **node,
                    "role": "root" if node["depth"] == 0 else "callee",
                    "hop": node["depth"],
                }
            elif node["depth"] == 0:
                nodes_by_id[node["id"]]["role"] = "root"
                nodes_by_id[node["id"]]["hop"] = 0

        return {
            "found": True,
            "query": symbol,
            "depth": depth,
            "symbol": callees["symbol"],
            "nodes": list(nodes_by_id.values()),
            "caller_edges": callers["edges"],
            "callee_edges": callees["edges"],
            "callers_truncated": callers["truncated"],
            "callees_truncated": callees["truncated"],
        }

    @app.get("/api/serve/signatures")
    def api_serve_signatures(
        query: str = Query(""),
        mode: Literal["substring", "prefix"] = Query("substring"),
        include_rpc: bool = Query(False),
    ) -> dict[str, Any]:
        _, serve = _require_graph(state)
        payload = serve.search_signatures(query, mode)
        if include_rpc:
            return {
                "data": payload,
                "rpc": _rpc_envelope(
                    "search_signatures", {"query": query, "mode": mode}, payload
                ),
            }
        return payload

    @app.get("/api/codemap")
    def api_codemap() -> dict[str, Any]:
        codemap_path = state.root / "CODEMAP.md"
        if not codemap_path.is_file():
            raise HTTPException(
                status_code=404,
                detail="CODEMAP.md not found; run atlas build first.",
            )
        text = codemap_path.read_text(encoding="utf-8", errors="replace")
        stats = _codemap_stats(state.root)
        present_sections = [
            sec for sec in _CODEMAP_SECTIONS if f"## {sec}" in text
        ]
        shards = state.graph.get("shards", []) if state.graph else []
        return {
            "content": text,
            "stats": stats,
            "sections": present_sections,
            "shards": shards,
        }

    @app.get("/api/shards/{key}")
    def api_shard(key: str) -> dict[str, Any]:
        if not _SHARD_KEY_RE.match(key):
            raise HTTPException(status_code=400, detail="Invalid shard key.")
        shard_path = (state.root / ".atlas" / "shards" / f"{key}.json").resolve()
        shards_root = (state.root / ".atlas" / "shards").resolve()
        if not shard_path.is_relative_to(shards_root):
            raise HTTPException(status_code=403, detail="Invalid shard path.")
        if not shard_path.is_file():
            raise HTTPException(status_code=404, detail=f"Shard not found: {key}")
        try:
            return json.loads(shard_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=500, detail=f"Invalid shard: {exc}") from exc

    @app.get("/api/check")
    def api_check() -> dict[str, Any]:
        return check_repository(state.root, include_drift_always=True)

    @app.get("/api/agents")
    def api_agents() -> dict[str, Any]:
        return _agents_summary(state.root)

    @app.post("/api/agents/init")
    def api_agents_init() -> dict[str, Any]:
        try:
            agents_path = init_lean_agents(state.root)
        except SlimError as exc:
            status = 409 if "already exists" in str(exc) else 400
            raise HTTPException(status_code=status, detail=str(exc)) from exc
        state.reload()
        return {
            "ok": True,
            "path": agents_path.relative_to(state.root).as_posix(),
            "agents": _agents_summary(state.root),
        }

    @app.post("/api/slim/preview")
    def api_slim_preview(body: SlimActionRequest | None = None) -> dict[str, Any]:
        req = body or SlimActionRequest()
        if not math.isfinite(req.max_cost_usd) or req.max_cost_usd < 0:
            raise HTTPException(
                status_code=400,
                detail="max_cost_usd must be a finite number zero or greater.",
            )
        try:
            preview = preview_slim(state.root, input_path=req.input_path)
        except SlimError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        llm_info = _slim_llm_status()
        est_cost = float(preview["cost_estimate"]["cost_usd"])
        return {
            **preview,
            **llm_info,
            "max_cost_usd": req.max_cost_usd,
            "within_max_cost": est_cost <= req.max_cost_usd,
        }

    @app.post("/api/slim/apply")
    def api_slim_apply(body: SlimActionRequest | None = None) -> dict[str, Any]:
        req = body or SlimActionRequest()
        phraser = None
        if not req.no_llm:
            try:
                phraser = trigger_phraser_from_environment()
            except SlimLLMError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if phraser is None:
                raise HTTPException(
                    status_code=400,
                    detail="ANTHROPIC_API_KEY is not set; use offline heuristic mode (--no-llm).",
                )
        try:
            report = slim_repository(
                state.root,
                input_path=req.input_path,
                no_llm=req.no_llm,
                max_cost_usd=req.max_cost_usd,
                phraser=phraser,
            )
        except (SlimBudgetError, SlimError, SlimLLMError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        state.reload()
        return {
            "ok": True,
            "agents_path": report.agents_path.relative_to(state.root).as_posix(),
            "lines": report.lines,
            "estimated_tokens": report.estimated_tokens,
            "estimated_cost_usd": round(report.estimated_cost_usd, 6),
            "llm_used": report.llm_used,
            "kept": list(report.kept),
            "relocated": list(report.relocated),
            "skills": [
                p.relative_to(state.root).as_posix() for p in report.skills
            ],
            "warnings": list(report.warnings),
        }

    @app.get("/api/eval")
    def api_eval() -> dict[str, Any]:
        repo_eval_dir = state.root / "eval"
        if (repo_eval_dir / "FREEZE.json").is_file():
            eval_dir = repo_eval_dir
            source = "repo"
        elif (DEFAULT_EVAL_DIR / "FREEZE.json").is_file():
            eval_dir = DEFAULT_EVAL_DIR
            source = "builtin"
        else:
            return {"available": False, "source": "unavailable"}

        freeze_result = verify_freeze(eval_dir)
        try:
            repos_data = json.loads(
                (eval_dir / "repos.json").read_text(encoding="utf-8")
            )
            tasks_data = json.loads(
                (eval_dir / "tasks.json").read_text(encoding="utf-8")
            )
            prompts_data = json.loads(
                (eval_dir / "prompts.json").read_text(encoding="utf-8")
            )
            rubric_data = json.loads(
                (eval_dir / "rubric.json").read_text(encoding="utf-8")
            )
        except (OSError, json.JSONDecodeError) as exc:
            raise HTTPException(
                status_code=500, detail=f"Failed to load Eval Suite data: {exc}"
            ) from exc

        tasks = tasks_data.get("tasks", [])
        by_repo: dict[str, int] = {}
        by_category: dict[str, int] = {}
        for task in tasks:
            r = str(task.get("repo", "unknown"))
            c = str(task.get("category", "unknown"))
            by_repo[r] = by_repo.get(r, 0) + 1
            by_category[c] = by_category.get(c, 0) + 1

        return {
            "available": True,
            "source": source,
            "freeze": {
                "ok": freeze_result.ok,
                "status": freeze_result.status,
                "freeze_hash": freeze_result.freeze_hash,
                "errors": list(freeze_result.errors),
                "drifted_files": list(freeze_result.drifted_files),
            },
            "runner": {
                "default_provider": "gemini",
                "default_gemini_model": DEFAULT_GEMINI_MODEL,
                "gemini_models": [
                    "gemini-3.8-flash",
                    "gemini-4-hydrogen",
                    "gemini-4-argon",
                    "gemini-4-neon",
                    "gemini-4-carbon",
                    "gemini-3.5-flash-lite",
                ],
                "default_groq_model": DEFAULT_GROQ_MODEL,
                "groq_models": [
                    "meta-llama/llama-4-scout-17b-16e-instruct",
                    "openai/gpt-oss-20b",
                    "qwen/qwen3-32b",
                    "openai/gpt-oss-120b",
                    "llama-3.3-70b-versatile",
                    "llama-3.1-8b-instant",
                ],
                "gemini_configured": bool(
                    os.environ.get("GEMINI_API_KEY", "").strip()
                    or os.environ.get("GOOGLE_API_KEY", "").strip()
                ),
                "groq_configured": bool(
                    os.environ.get("GROQ_API_KEY", "").strip()
                ),
                "anthropic_configured": bool(
                    os.environ.get("ANTHROPIC_API_KEY", "").strip()
                ),
                "openai_configured": bool(
                    os.environ.get("OPENAI_API_KEY", "").strip()
                ),
            },
            "repos": repos_data.get("repos", {}),
            "fallback": repos_data.get("fallback"),
            "prompts": {
                "fixed_model_version": prompts_data.get("fixed_model_version"),
                "max_steps": prompts_data.get("max_steps"),
                "temperature": prompts_data.get("temperature"),
                "modes": prompts_data.get("modes", {}),
            },
            "rubric": {
                "pass_threshold": rubric_data.get("pass_threshold"),
                "required_scoreboard_metrics": rubric_data.get(
                    "required_scoreboard_metrics", []
                ),
                "categories": rubric_data.get("categories", {}),
            },
            "summary": {
                "total_tasks": len(tasks),
                "by_repo": by_repo,
                "by_category": by_category,
            },
            "tasks": tasks,
        }

    @app.post("/api/eval/compare")
    def api_eval_compare(body: EvalCompareRequest) -> dict[str, Any]:
        state.reload()
        _require_graph(state)
        question = body.question.strip()
        if not question:
            raise HTTPException(status_code=400, detail="Question must not be empty.")
        if body.max_steps < 1 or body.max_steps > 30:
            raise HTTPException(
                status_code=400, detail="max_steps must be between 1 and 30."
            )
        default_model = (
            DEFAULT_GROQ_MODEL if body.provider == "groq" else DEFAULT_GEMINI_MODEL
        )
        model_id = body.model_id.strip() or default_model
        eval_dir = (
            state.root / "eval"
            if (state.root / "eval" / "prompts.json").is_file()
            else DEFAULT_EVAL_DIR
        )
        explicit_key = body.api_key.strip() if body.api_key and body.api_key.strip() else None
        selected_modes = (
            ("atlas", "grep_only") if body.modes == "both" else (body.modes,)
        )
        try:
            client = create_model_client(
                body.provider, model_id, api_key=explicit_key
            )
            return run_live_comparison(
                state.root,
                question=question,
                model_client=client,
                eval_dir=eval_dir,
                modes=selected_modes,
                max_steps=body.max_steps,
                scope=body.scope,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=500, detail=f"{type(exc).__name__}: {exc}"
            ) from exc

    @app.get("/api/export/status")
    def api_export_status() -> dict[str, Any]:
        expected_hash = state.graph.get("graph_hash") if state.graph else None
        return _bundle_status(state.root, expected_hash)

    @app.get("/api/export/viewer", response_class=HTMLResponse)
    def api_export_viewer():
        viewer_path = state.root / BUNDLE_DIR / "viewer" / "index.html"
        if not viewer_path.is_file():
            raise HTTPException(
                status_code=404,
                detail="atlas-bundle/viewer/index.html not found; run atlas export first.",
            )
        return HTMLResponse(viewer_path.read_text(encoding="utf-8", errors="replace"))

    @app.post("/api/export")
    def api_export() -> dict[str, Any]:
        try:
            report = export_repository(state.root)
        except ExportError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "ok": True,
            "files": [str(f) for f in report.files],
            "source_sha": report.source_sha,
            "graph_hash": report.graph_hash,
            "status": _bundle_status(state.root, report.graph_hash),
        }

    @app.post("/api/build")
    def api_build() -> dict[str, Any]:
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with redirect_stdout(out_buf), redirect_stderr(err_buf):
            code = run_build(str(state.root))
        state.reload()
        warnings = [
            line.strip()
            for line in err_buf.getvalue().splitlines()
            if line.strip()
        ]
        if code != 0:
            raise HTTPException(
                status_code=500,
                detail=warnings[-1] if warnings else "atlas build failed",
            )
        return {
            "ok": True,
            "summary": out_buf.getvalue().strip(),
            "warnings": warnings,
            "overview": _overview_payload(state),
        }

    if static_dir.is_dir() and (static_dir / "index.html").is_file():
        assets_dir = static_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def _spa_fallback(full_path: str):
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Not found")
            candidate = (static_dir / full_path).resolve()
            if (
                full_path
                and candidate.is_relative_to(static_dir.resolve())
                and candidate.is_file()
            ):
                return FileResponse(candidate)
            return FileResponse(static_dir / "index.html")

    return app
