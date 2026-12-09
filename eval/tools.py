"""Workspace tool adapters for Atlas and grep-only evaluation modes."""

from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import IO, Any

REPO_ROOT = Path(__file__).resolve().parents[1]
MCP_PROTOCOL_VERSION = "2025-06-18"


class ToolSecurityError(PermissionError, ValueError):
    """Raised when a tool path violates repo confinement or mode restrictions."""


def _validate_relative_path(
    repo_root: Path,
    raw_path: str,
    *,
    forbidden_roots: tuple[str, ...] = (".atlas",),
    forbidden_files: tuple[str, ...] = (),
    allow_root: bool = False,
) -> tuple[Path, str]:
    """Validate `raw_path` stays inside `repo_root` and obeys forbidden path rules.

    Returns `(resolved_target, normalized_posix_relative_path)`.
    """

    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ToolSecurityError("Path must be a non-empty string.")

    stripped = raw_path.strip()
    if stripped.startswith(("/", "\\")) or PureWindowsPath(stripped).is_absolute() or PurePosixPath(stripped).is_absolute():
        raise ToolSecurityError("Absolute paths are not allowed.")
    if ":" in stripped.split("/", 1)[0].split("\\", 1)[0]:
        raise ToolSecurityError("Drive-prefixed paths are not allowed.")

    posix_parts = [p for p in stripped.replace("\\", "/").split("/") if p not in ("", ".")]
    if ".." in posix_parts:
        raise ToolSecurityError("Path traversal (`..`) is not allowed.")

    root_resolved = repo_root.resolve()
    candidate = root_resolved.joinpath(*posix_parts).resolve()
    if not candidate.is_relative_to(root_resolved):
        raise ToolSecurityError("Path escapes repository root.")

    rel_parts = candidate.relative_to(root_resolved).parts
    if not rel_parts:
        if allow_root:
            return candidate, "."
        raise ToolSecurityError("Repository root itself is not a readable file.")

    rel_posix = PurePosixPath(*rel_parts).as_posix()
    if rel_parts[0] in forbidden_roots:
        raise ToolSecurityError(f"Access to `{rel_parts[0]}/` is forbidden in this mode.")
    if rel_posix in forbidden_files:
        raise ToolSecurityError(f"Access to `{rel_posix}` is forbidden in this mode.")

    return candidate, rel_posix


def _read_lines_slice(
    target: Path,
    rel_posix: str,
    *,
    start_line: int = 1,
    end_line: int | None = 200,
) -> dict[str, Any]:
    """Read 1-indexed inclusive line range `[start_line, end_line]` from `target`."""

    if not target.exists():
        raise FileNotFoundError(f"File not found: {rel_posix}")
    if not target.is_file():
        raise IsADirectoryError(f"Path is not a file: {rel_posix}")
    if isinstance(start_line, bool) or not isinstance(start_line, int) or start_line < 1:
        raise ValueError("start_line must be an integer >= 1.")
    if end_line is not None and (
        isinstance(end_line, bool) or not isinstance(end_line, int) or end_line < start_line
    ):
        raise ValueError("end_line must be an integer >= start_line.")

    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    total_lines = len(lines)
    if total_lines == 0:
        return {
            "path": rel_posix,
            "start_line": start_line,
            "end_line": start_line - 1,
            "total_lines": 0,
            "content": "",
        }

    requested_end = total_lines if end_line is None else end_line
    actual_end = min(requested_end, total_lines)
    selected = lines[start_line - 1 : actual_end]
    return {
        "path": rel_posix,
        "start_line": start_line,
        "end_line": actual_end if start_line <= total_lines else total_lines,
        "total_lines": total_lines,
        "content": "\n".join(selected),
    }


def build_atlas_env() -> dict[str, str]:
    """Build subprocess environment ensuring the repository root is on `PYTHONPATH`."""

    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    root_str = str(REPO_ROOT)
    if existing:
        parts = existing.split(os.pathsep)
        if root_str not in parts:
            env["PYTHONPATH"] = os.pathsep.join([root_str, existing])
    else:
        env["PYTHONPATH"] = root_str
    return env


class _BaseWorkspaceTools:
    """Shared tool dispatch wrapper catching expected tool errors for agent loops."""

    _tool_schemas: tuple[dict[str, Any], ...] = ()

    def tool_definitions(self) -> list[dict[str, Any]]:
        """Return JSON-schema tool definitions allowed in this mode."""

        return [dict(item) for item in self._tool_schemas]

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """Dispatch a tool call by name and return JSON-serializable output or error."""

        args = arguments if isinstance(arguments, dict) else {}
        allowed = {schema["name"] for schema in self._tool_schemas}
        if name not in allowed:
            return {"error": f"Tool `{name}` is not allowed in this evaluation mode."}
        method = getattr(self, name)
        try:
            return method(**args)
        except Exception as exc:
            return {"error": str(exc)}


class AtlasWorkspaceTools(_BaseWorkspaceTools):
    """Context manager wrapping a persistent `atlas serve` session plus file reads."""

    _tool_schemas: tuple[dict[str, Any], ...] = (
        {
            "name": "read_codemap",
            "description": "Read CODEMAP.md by section or line slice.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "section": {"type": "string", "description": "Topology|Entries|Call chains|Signatures|Data flow|Opaque files"},
                    "start_line": {"type": "integer"},
                    "end_line": {"type": "integer"},
                },
                "required": [],
            },
        },
        {
            "name": "list_entries",
            "description": "List Entry points (optional kind, path).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["cli", "route", "export"]},
                    "path": {"type": "string"},
                },
                "required": [],
            },
        },
        {
            "name": "resolve_symbol",
            "description": "Resolve symbol id, qualified name, or bare name.",
            "inputSchema": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
        {
            "name": "get_callers",
            "description": "Callers of symbol (depth 1-3).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string"},
                    "depth": {"type": "integer"},
                },
                "required": ["symbol"],
            },
        },
        {
            "name": "get_callees",
            "description": "Callees of symbol (depth 1-3).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string"},
                    "depth": {"type": "integer"},
                },
                "required": ["symbol"],
            },
        },
        {
            "name": "search_signatures",
            "description": "Search signatures by query/keywords and/or repo-relative path.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "path": {"type": "string"},
                    "mode": {"type": "string", "enum": ["substring", "prefix"]},
                },
                "required": [],
            },
        },
        {
            "name": "read_file",
            "description": "Read 1-indexed file slice (.atlas/ forbidden).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "start_line": {"type": "integer"},
                    "end_line": {"type": "integer"},
                },
                "required": ["path"],
            },
        },
    )

    _compact_tool_schemas: tuple[dict[str, Any], ...] = (
        {
            "name": "read_codemap",
            "description": "Read CODEMAP.md.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "section": {"type": "string"},
                    "start_line": {"type": "integer"},
                    "end_line": {"type": "integer"},
                },
            },
        },
        {
            "name": "list_entries",
            "description": "List cli/route/export entries.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["cli", "route", "export"]},
                    "path": {"type": "string"},
                },
            },
        },
        {
            "name": "resolve_symbol",
            "description": "Resolve symbol id/name.",
            "inputSchema": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
        {
            "name": "get_callers",
            "description": "Callers (depth 1-3).",
            "inputSchema": {
                "type": "object",
                "properties": {"symbol": {"type": "string"}, "depth": {"type": "integer"}},
                "required": ["symbol"],
            },
        },
        {
            "name": "get_callees",
            "description": "Callees (depth 1-3).",
            "inputSchema": {
                "type": "object",
                "properties": {"symbol": {"type": "string"}, "depth": {"type": "integer"}},
                "required": ["symbol"],
            },
        },
        {
            "name": "search_signatures",
            "description": "Search signatures by query ('a|b') or path.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "path": {"type": "string"},
                    "mode": {"type": "string"},
                },
            },
        },
        {
            "name": "read_file",
            "description": "Read file lines.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "start_line": {"type": "integer"},
                    "end_line": {"type": "integer"},
                },
                "required": ["path"],
            },
        },
    )

    def __init__(
        self,
        repo_root: Path | str,
        *,
        scope: str | None = None,
        compact_schemas: bool = False,
        include_file_siblings: bool = False,
    ) -> None:
        self.repo_root = Path(repo_root).resolve()
        self._proc: subprocess.Popen[bytes] | None = None
        self._stderr_file: IO[bytes] | None = None
        self._next_id = 1
        self._all_symbols_cache: list[dict[str, Any]] | None = None
        self._symbols_by_id_cache: dict[str, dict[str, Any]] | None = None
        self._callees_cache: dict[str, list[str]] = {}
        self._compact_schemas = compact_schemas
        self._include_file_siblings = include_file_siblings
        self._scope: str | None = None
        if scope and scope.strip():
            try:
                _, rel_scope = _validate_relative_path(
                    self.repo_root, scope.strip(), forbidden_roots=(".atlas",), allow_root=True
                )
                if rel_scope != ".":
                    self._scope = rel_scope
            except ToolSecurityError:
                self._scope = None

    def tool_definitions(self) -> list[dict[str, Any]]:
        """Return JSON-schema tool definitions allowed in this mode."""

        schemas = self._compact_tool_schemas if self._compact_schemas else self._tool_schemas
        return [dict(item) for item in schemas]

    def __enter__(self) -> AtlasWorkspaceTools:
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def start(self) -> None:
        """Spawn `python -m atlas serve <repo_root>` and complete MCP initialization."""

        if self._proc is not None:
            return
        self._stderr_file = tempfile.TemporaryFile()
        self._proc = subprocess.Popen(
            [sys.executable, "-m", "atlas", "serve", str(self.repo_root)],
            cwd=str(self.repo_root),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._stderr_file,
            env=build_atlas_env(),
        )
        try:
            init_resp = self._rpc_request(
                "initialize",
                {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "atlas-eval", "version": "1.0"},
                },
            )
            if "error" in init_resp:
                raise RuntimeError(f"atlas serve initialize failed: {init_resp['error']}")
            self._rpc_notify("notifications/initialized", {})
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        """Terminate the persistent `atlas serve` subprocess cleanly."""

        proc = self._proc
        self._proc = None
        self._all_symbols_cache = None
        self._symbols_by_id_cache = None
        self._callees_cache.clear()
        stderr_file = self._stderr_file
        self._stderr_file = None
        if proc is not None:
            if proc.stdin is not None:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except OSError:
                    pass
        if stderr_file is not None:
            try:
                stderr_file.close()
            except OSError:
                pass

    def _require_proc(self) -> subprocess.Popen[bytes]:
        if self._proc is None or self._proc.stdin is None or self._proc.stdout is None:
            raise RuntimeError("AtlasWorkspaceTools session is not active; use `with AtlasWorkspaceTools(...)`.")
        return self._proc

    def _send_line(self, payload: dict[str, Any]) -> None:
        proc = self._require_proc()
        assert proc.stdin is not None
        encoded = (json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
        proc.stdin.write(encoded)
        proc.stdin.flush()

    def _rpc_notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self._send_line(message)

    def _rpc_request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        proc = self._require_proc()
        assert proc.stdout is not None
        request_id = self._next_id
        self._next_id += 1
        message: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        self._send_line(message)

        while True:
            raw_line = proc.stdout.readline()
            if not raw_line:
                stderr_text = ""
                if self._stderr_file is not None:
                    self._stderr_file.seek(0)
                    stderr_text = self._stderr_file.read().decode("utf-8", errors="replace").strip()
                raise RuntimeError(f"atlas serve closed stdout unexpectedly: {stderr_text}")
            text = raw_line.decode("utf-8").strip()
            if not text:
                continue
            response = json.loads(text)
            if response.get("id") == request_id:
                return response

    def _call_mcp_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        response = self._rpc_request("tools/call", {"name": name, "arguments": arguments})
        if "error" in response:
            raise RuntimeError(f"atlas serve tool `{name}` error: {response['error']}")
        result = response.get("result", {})
        if isinstance(result.get("structuredContent"), dict):
            return result["structuredContent"]
        content = result.get("content", [])
        if content and isinstance(content[0], dict) and isinstance(content[0].get("text"), str):
            return json.loads(content[0]["text"])
        return result

    def _all_symbols(self) -> list[dict[str, Any]]:
        if self._all_symbols_cache is None:
            res = self._call_mcp_tool("search_signatures", {"query": "", "mode": "substring"})
            matches = res.get("matches")
            self._all_symbols_cache = list(matches) if isinstance(matches, list) else []
            self._symbols_by_id_cache = {
                str(s["id"]): s for s in self._all_symbols_cache if isinstance(s, dict) and "id" in s
            }
        return self._all_symbols_cache

    def _symbols_by_id(self) -> dict[str, dict[str, Any]]:
        if self._symbols_by_id_cache is None:
            self._all_symbols()
        assert self._symbols_by_id_cache is not None
        return self._symbols_by_id_cache

    def _in_scope(self, path_value: Any) -> bool:
        if not self._scope or not isinstance(path_value, str):
            return False
        return path_value == self._scope or path_value.startswith(self._scope + "/")

    def _filter_or_prioritize_scope(self, symbols: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not self._scope or not symbols:
            return symbols
        in_scope = [s for s in symbols if self._in_scope(s.get("path"))]
        return in_scope if in_scope else symbols

    def _prioritize_scope(self, symbols: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not self._scope or len(symbols) <= 1:
            return symbols
        in_scope = [s for s in symbols if self._in_scope(s.get("path"))]
        if not in_scope or len(in_scope) == len(symbols):
            return symbols
        out_scope = [s for s in symbols if not self._in_scope(s.get("path"))]
        return in_scope + out_scope

    @staticmethod
    def _filter_symbols_by_path(symbols: list[dict[str, Any]], rel_posix: str) -> list[dict[str, Any]]:
        if rel_posix == ".":
            return list(symbols)
        prefix = rel_posix.rstrip("/") + "/"
        return [
            sym
            for sym in symbols
            if sym.get("path") == rel_posix or str(sym.get("path", "")).startswith(prefix)
        ]

    @staticmethod
    def _symbol_haystack(sym: dict[str, Any]) -> str:
        decs = sym.get("decorators") or ()
        dec_text = " ".join(str(d) for d in decs) if isinstance(decs, (list, tuple)) else ""
        return f"{sym.get('signature', '')} {sym.get('qualified_name', '')} {sym.get('path', '')} {dec_text}".lower()

    def _callees_for_symbol(self, sym: dict[str, Any], *, max_items: int = 6) -> list[str]:
        sid = sym.get("id")
        if not isinstance(sid, str) or not sid:
            return []
        if sid in self._callees_cache:
            return list(self._callees_cache[sid])
        res = self._call_mcp_tool("get_callees", {"symbol": sid, "depth": 1})
        nodes = res.get("nodes") if isinstance(res, dict) else None
        if not isinstance(nodes, list):
            self._callees_cache[sid] = []
            return []
        src_path = str(sym.get("path", ""))
        calls: list[str] = []
        for node in nodes:
            if not isinstance(node, dict) or node.get("depth") != 1:
                continue
            nid = str(node.get("id", ""))
            npath = str(node.get("path", ""))
            nqname = str(node.get("qualified_name") or (nid.split("#", 1)[1] if "#" in nid else nid))
            label = nqname if (npath == src_path or not npath) else f"{npath}#{nqname}"
            if label and label not in calls:
                calls.append(label)
        if len(calls) > max_items:
            calls = [*calls[:max_items], f"+{len(calls) - max_items} more"]
        self._callees_cache[sid] = calls
        return list(calls)

    def _attach_calls(self, symbols: list[dict[str, Any]], *, max_symbols: int = 3) -> list[dict[str, Any]]:
        if not self._include_file_siblings or not symbols or len(symbols) > max_symbols:
            return symbols
        enriched: list[dict[str, Any]] = []
        for sym in symbols:
            if not isinstance(sym, dict):
                enriched.append(sym)
                continue
            calls = self._callees_for_symbol(sym)
            if calls:
                item = dict(sym)
                item["calls"] = calls
                enriched.append(item)
            else:
                enriched.append(sym)
        return enriched

    @staticmethod
    def _match_symbols(symbols: list[dict[str, Any]], query: str, mode: str) -> list[dict[str, Any]]:
        cleaned = query.strip()
        if not cleaned or cleaned == "*":
            return list(symbols)
        if mode == "prefix":
            exact = [s for s in symbols if str(s.get("signature", "")).startswith(query)]
            if exact:
                return exact
            q_low = cleaned.lower()
            return [s for s in symbols if str(s.get("signature", "")).lower().startswith(q_low)]

        if "|" in cleaned or ("," in cleaned and "(" not in cleaned):
            sep = "|" if "|" in cleaned else ","
            or_terms = [t.strip() for t in cleaned.split(sep) if t.strip()]
            if len(or_terms) > 1 or (sep == "|" and or_terms):
                matched_map: dict[str, tuple[int, dict[str, Any]]] = {}
                for term in or_terms:
                    for sym in AtlasWorkspaceTools._match_symbols(symbols, term, mode):
                        sid = str(sym.get("id", ""))
                        if sid in matched_map:
                            hits, obj = matched_map[sid]
                            matched_map[sid] = (hits + 1, obj)
                        else:
                            matched_map[sid] = (1, sym)
                ranked = sorted(
                    matched_map.values(),
                    key=lambda item: (
                        -item[0],
                        str(item[1].get("path", "")),
                        int(item[1].get("line", 0)),
                        str(item[1].get("id", "")),
                    ),
                )
                return [item[1] for item in ranked]

        exact = [s for s in symbols if query in str(s.get("signature", ""))]
        q_low = cleaned.lower()
        ci_broad = [
            s
            for s in symbols
            if q_low in AtlasWorkspaceTools._symbol_haystack(s)
        ]
        # For plain keyword queries (no signature syntax like '(' or 'def '), merge broader
        # case-insensitive/path/decorator matches after exact signature hits so keyword searches
        # do not stop early on a single incidental parameter match.
        is_sig_syntax = any(ch in cleaned for ch in ("(", ")", "->", ":")) or cleaned.startswith(("def ", "async def ", "class ", "function "))
        if exact and is_sig_syntax:
            return exact
        if exact or ci_broad:
            seen_ids: set[str] = set()
            merged: list[dict[str, Any]] = []
            for group in (
                exact,
                [s for s in ci_broad if q_low in str(s.get("qualified_name", "")).lower()],
                [s for s in ci_broad if q_low in str(s.get("signature", "")).lower()],
                ci_broad,
            ):
                for s in group:
                    sid = str(s.get("id", ""))
                    if sid not in seen_ids:
                        seen_ids.add(sid)
                        merged.append(s)
            return merged

        tokens = [tok.lower() for tok in re.split(r"[\s|,;]+", cleaned) if tok]
        if len(tokens) <= 1:
            return []

        and_matches = [
            s
            for s in symbols
            if all(tok in AtlasWorkspaceTools._symbol_haystack(s) for tok in tokens)
        ]
        if and_matches:
            return and_matches

        scored: list[tuple[int, str, int, str, dict[str, Any]]] = []
        for s in symbols:
            hay = AtlasWorkspaceTools._symbol_haystack(s)
            hits = sum(1 for tok in tokens if tok in hay)
            if hits > 0:
                scored.append(
                    (-hits, str(s.get("path", "")), int(s.get("line", 0)), str(s.get("id", "")), s)
                )
        scored.sort(key=lambda item: item[:4])
        return [item[4] for item in scored]

    def list_entries(
        self, kind: str | None = None, path: str | None = None
    ) -> dict[str, Any]:
        """Forward `list_entries` to `atlas serve`, optionally filtered by kind, path, or scope."""

        result = self._call_mcp_tool("list_entries", {})
        explicit_path = path is not None and bool(path.strip())
        if kind is None and not explicit_path and not self._scope:
            return result
        groups = result.get("groups") if isinstance(result.get("groups"), dict) else {}
        if kind is not None and kind not in groups:
            raise ValueError(f"Unknown entry kind {kind!r}; expected one of {sorted(groups)}")

        rel_posix: str | None = None
        if explicit_path:
            assert path is not None
            _, rel_posix = _validate_relative_path(
                self.repo_root, path, forbidden_roots=(".atlas",), allow_root=True
            )
            if rel_posix == ".":
                rel_posix = None
        elif self._scope:
            rel_posix = self._scope

        selected_kinds = (kind,) if kind is not None else tuple(groups.keys())
        filtered_groups: dict[str, list[dict[str, Any]]] = {}
        total = 0
        total_unscoped = sum(len(groups.get(k, [])) for k in selected_kinds)
        for k in selected_kinds:
            items = groups.get(k, [])
            if rel_posix is not None:
                prefix = rel_posix.rstrip("/") + "/"
                items = [
                    item
                    for item in items
                    if item.get("path") == rel_posix
                    or str(item.get("path", "")).startswith(prefix)
                ]
            filtered_groups[k] = items
            total += len(items)

        # If implicit scope matched 0 entries (e.g. asking for frontend exports when scoped to backend),
        # fall back to unfiltered entries for the requested kind(s) instead of returning empty.
        if not explicit_path and self._scope and total == 0 and total_unscoped > 0:
            filtered_groups = {k: list(groups.get(k, [])) for k in selected_kinds}
            total = total_unscoped
            rel_posix = None

        payload: dict[str, Any] = {"count": total, "groups": filtered_groups}
        if kind is not None:
            payload["kind"] = kind
        if rel_posix is not None:
            if explicit_path:
                payload["path"] = rel_posix
            elif total < total_unscoped:
                payload["scoped_to"] = rel_posix
                payload["out_of_scope_omitted"] = total_unscoped - total
        return payload

    @staticmethod
    def _normalize_symbol_query(symbol_or_query: str) -> str:
        text = symbol_or_query.strip()
        if not text or text.startswith("symbol:") or "#" not in text:
            return text
        path_part, name_part = text.split("#", 1)
        clean_path = path_part.replace("\\", "/").lstrip("./")
        if clean_path and name_part:
            return f"symbol:{clean_path}#{name_part}"
        return text

    def resolve_symbol(self, query: str) -> dict[str, Any]:
        """Forward `resolve_symbol` to `atlas serve`, enriching ambiguous candidates or file paths."""

        norm_query = self._normalize_symbol_query(query) if isinstance(query, str) else query
        result = self._call_mcp_tool("resolve_symbol", {"query": norm_query})
        if result.get("found") and isinstance(result.get("symbol"), dict):
            if self._include_file_siblings:
                enriched_sym = self._attach_calls([result["symbol"]], max_symbols=1)[0]
                return dict(result, symbol=enriched_sym)
            return result
        if not result.get("found"):
            if result.get("reason") == "ambiguous" and isinstance(result.get("candidates"), list):
                by_id = self._symbols_by_id()
                enriched: list[dict[str, Any]] = []
                for cand in result["candidates"]:
                    if not isinstance(cand, dict):
                        continue
                    cid = cand.get("id")
                    full = by_id.get(cid) if isinstance(cid, str) else None
                    if full is not None:
                        item = dict(cand)
                        item["signature"] = full.get("signature", "")
                        if "end_line" in full:
                            item["end_line"] = full["end_line"]
                        enriched.append(item)
                    else:
                        enriched.append(cand)
                result = dict(result, candidates=self._prioritize_scope(enriched))
                return result
            if isinstance(query, str) and ("/" in query or query.endswith((".py", ".ts", ".tsx", ".js", ".jsx"))):
                try:
                    _, rel_posix = _validate_relative_path(self.repo_root, query, forbidden_roots=(".atlas",), allow_root=True)
                except ToolSecurityError:
                    return result
                path_syms = self._filter_symbols_by_path(self._all_symbols(), rel_posix)
                if path_syms:
                    return {
                        "found": False,
                        "query": query,
                        "reason": "file_path_not_symbol",
                        "path": rel_posix,
                        "file_symbols": path_syms,
                    }
        return result

    def get_callers(self, symbol: str, depth: int = 1) -> dict[str, Any]:
        """Forward `get_callers` to `atlas serve`."""

        norm_sym = self._normalize_symbol_query(symbol) if isinstance(symbol, str) else symbol
        return self._call_mcp_tool("get_callers", {"symbol": norm_sym, "depth": depth})

    def get_callees(self, symbol: str, depth: int = 1) -> dict[str, Any]:
        """Forward `get_callees` to `atlas serve`."""

        norm_sym = self._normalize_symbol_query(symbol) if isinstance(symbol, str) else symbol
        return self._call_mcp_tool("get_callees", {"symbol": norm_sym, "depth": depth})

    def search_signatures(
        self,
        query: str = "",
        mode: str = "substring",
        path: str | None = None,
    ) -> dict[str, Any]:
        """Search Code Graph signatures with optional path filter and multi-term fallback."""

        if not isinstance(query, str):
            raise ValueError("query must be a string.")
        if mode not in ("substring", "prefix"):
            raise ValueError("mode must be substring or prefix.")

        if path is not None and path.strip():
            _, rel_posix = _validate_relative_path(
                self.repo_root, path, forbidden_roots=(".atlas",), allow_root=True
            )
            scoped = self._filter_symbols_by_path(self._all_symbols(), rel_posix)
            matches = self._match_symbols(scoped, query, mode)
            enriched_matches = self._attach_calls(matches, max_symbols=3)
            payload: dict[str, Any] = {
                "query": query,
                "mode": mode,
                "path": rel_posix,
                "count": len(enriched_matches),
                "matches": enriched_matches,
            }
            if not matches and 0 < len(scoped) <= 20:
                enriched_scoped = self._attach_calls(scoped, max_symbols=3)
                payload["count"] = len(enriched_scoped)
                payload["matches"] = enriched_scoped
                payload["note"] = f"No query match; returning all {len(enriched_scoped)} symbols in {rel_posix}."
            elif (
                self._include_file_siblings
                and query.strip()
                and 0 < len(matches) < len(scoped) <= 20
                and all(s.get("path") == rel_posix for s in scoped)
            ):
                matched_ids = {s.get("id") for s in matches}
                siblings = [s for s in scoped if s.get("id") not in matched_ids]
                payload["other_in_file"] = siblings
            return payload

        if not query.strip():
            raise ValueError("Provide a non-empty `query` or a `path` filter.")

        if mode == "prefix":
            direct = self._call_mcp_tool("search_signatures", {"query": query, "mode": mode})
            if self._scope and isinstance(direct.get("matches"), list):
                scoped_matches = self._filter_or_prioritize_scope(direct["matches"])
                direct = dict(direct, count=len(scoped_matches), matches=scoped_matches)
            return direct

        all_syms = self._all_symbols()
        stripped = query.strip().replace("\\", "/")
        if "/" in stripped or stripped.endswith((".py", ".ts", ".tsx", ".js", ".jsx")):
            try:
                _, rel_posix = _validate_relative_path(
                    self.repo_root, stripped, forbidden_roots=(".atlas",), allow_root=True
                )
            except ToolSecurityError:
                rel_posix = ""
            if rel_posix and rel_posix != ".":
                path_matches = self._attach_calls(
                    self._filter_symbols_by_path(all_syms, rel_posix), max_symbols=3
                )
                if path_matches:
                    return {
                        "query": query,
                        "mode": mode,
                        "path": rel_posix,
                        "count": len(path_matches),
                        "matches": path_matches,
                    }

        matched_all = self._filter_or_prioritize_scope(self._match_symbols(all_syms, query, mode))
        # Prefer production source files over scripts/tests when matching broad keywords.
        def _prod_rank(sym: dict[str, Any]) -> int:
            p = str(sym.get("path", "")).lower()
            if "/scripts/" in p or p.startswith("scripts/") or "/test" in p or Path(p).name.startswith("test_"):
                return 1
            return 0

        if len(matched_all) > 1:
            matched_all = sorted(matched_all, key=_prod_rank)
        smart_matches = self._attach_calls(matched_all, max_symbols=3)
        return {
            "query": query,
            "mode": mode,
            "count": len(smart_matches),
            "matches": smart_matches,
        }

    def read_codemap(
        self,
        start_line: int = 1,
        end_line: int | None = None,
        section: str | None = None,
    ) -> dict[str, Any]:
        """Read `CODEMAP.md` (or a named `## Section`) from `repo_root`."""

        target, rel_posix = _validate_relative_path(self.repo_root, "CODEMAP.md", forbidden_roots=(".atlas",))
        if not target.exists():
            raise FileNotFoundError(f"File not found: {rel_posix}")
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        total_lines = len(lines)

        headings: list[tuple[str, int]] = [
            (line[3:].strip(), idx)
            for idx, line in enumerate(lines, start=1)
            if line.startswith("## ")
        ]
        section_ranges: dict[str, str] = {}
        for i, (heading, h_start) in enumerate(headings):
            h_end = headings[i + 1][1] - 1 if i + 1 < len(headings) else total_lines
            section_ranges[heading] = f"{h_start}-{h_end}"

        if self._scope and not (section and section.strip()) and start_line == 1 and end_line is None:
            scope_prefix = self._scope.rstrip("/") + "/"
            scoped_rows = [
                ln
                for ln in lines
                if (ln.startswith(f"| `{self._scope}`") or ln.startswith(f"| `{scope_prefix}"))
            ]
            if scoped_rows:
                content_lines = [
                    f"Scoped CODEMAP ({self._scope}) — {len(scoped_rows)} files:",
                    "| Path | Lang | Lines | Symbols | Opaque |",
                    *scoped_rows,
                ]
                return {
                    "path": rel_posix,
                    "start_line": 1,
                    "end_line": len(content_lines),
                    "total_lines": total_lines,
                    "sections": section_ranges,
                    "content": "\n".join(content_lines),
                }

        eff_start = start_line
        eff_end = end_line
        if section and section.strip():
            needle = section.strip().lower()
            matched_idx = next(
                (i for i, (h, _) in enumerate(headings) if needle in h.lower()),
                None,
            )
            if matched_idx is None:
                raise ValueError(
                    f"Section {section!r} not found in CODEMAP.md; available: {[h for h, _ in headings]}"
                )
            sec_start = headings[matched_idx][1]
            sec_end = (
                headings[matched_idx + 1][1] - 1
                if matched_idx + 1 < len(headings)
                else total_lines
            )
            eff_start = max(start_line, sec_start)
            eff_end = min(end_line, sec_end) if end_line is not None else sec_end

        result = _read_lines_slice(target, rel_posix, start_line=eff_start, end_line=eff_end)
        if total_lines > 120 and section_ranges and not (section and section.strip()):
            result["sections"] = section_ranges
        return result

    def read_file(
        self,
        path: str,
        start_line: int = 1,
        end_line: int = 200,
        line_start: int | None = None,
        line_end: int | None = None,
    ) -> dict[str, Any]:
        """Read a line slice from a repository file while blocking `.atlas/` and escapes."""

        eff_start = line_start if (line_start is not None and start_line == 1) else start_line
        eff_end = line_end if (line_end is not None and end_line == 200) else end_line
        target, rel_posix = _validate_relative_path(self.repo_root, path, forbidden_roots=(".atlas",))
        return _read_lines_slice(target, rel_posix, start_line=eff_start, end_line=eff_end)


class GrepWorkspaceTools(_BaseWorkspaceTools):
    """Context manager providing grep-only navigation while blocking Atlas artifacts."""

    _FORBIDDEN_ROOTS: tuple[str, ...] = (".atlas", ".git")
    _FORBIDDEN_FILES: tuple[str, ...] = ("CODEMAP.md",)

    _tool_schemas: tuple[dict[str, Any], ...] = (
        {
            "name": "list_files",
            "description": "List repository files (excluding `.atlas/` and `CODEMAP.md`).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "glob": {"type": "string"},
                    "limit": {"type": "integer", "minimum": 1, "default": 200},
                },
                "required": [],
            },
        },
        {
            "name": "grep_search",
            "description": "Regex search across repository files (excluding `.atlas/` and `CODEMAP.md`).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string"},
                    "path": {"type": "string"},
                    "max_results": {"type": "integer", "minimum": 1, "default": 50},
                },
                "required": ["pattern"],
            },
        },
        {
            "name": "read_file",
            "description": "Read a line slice from a repository file (`.atlas/` and `CODEMAP.md` forbidden).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "start_line": {"type": "integer", "minimum": 1, "default": 1},
                    "end_line": {"type": "integer", "minimum": 1, "default": 200},
                },
                "required": ["path"],
            },
        },
    )

    def __init__(
        self,
        repo_root: Path | str,
        *,
        extra_ignored_dirs: tuple[str, ...] = (),
        max_file_bytes: int | None = None,
    ) -> None:
        self.repo_root = Path(repo_root).resolve()
        self._ignored_dirs = frozenset((*self._FORBIDDEN_ROOTS, *extra_ignored_dirs))
        self._max_file_bytes = max_file_bytes

    def __enter__(self) -> GrepWorkspaceTools:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        """No-op cleanup for symmetric context-manager lifecycle."""

    def _iter_allowed_files(self, search_root: Path | None = None) -> list[tuple[Path, str]]:
        root_resolved = self.repo_root
        start = search_root if search_root is not None else root_resolved
        if start.is_file():
            resolved_file = start.resolve()
            if not resolved_file.is_relative_to(root_resolved):
                return []
            rel_posix = resolved_file.relative_to(root_resolved).as_posix()
            parts = resolved_file.relative_to(root_resolved).parts
            if parts[0] in self._FORBIDDEN_ROOTS or rel_posix in self._FORBIDDEN_FILES:
                return []
            return [(resolved_file, rel_posix)]

        collected: list[tuple[Path, str]] = []
        for dirpath, dirnames, filenames in os.walk(start, followlinks=False):
            current_dir = Path(dirpath)
            kept_dirs: list[str] = []
            for dname in sorted(dirnames):
                candidate_dir = (current_dir / dname).resolve()
                if not candidate_dir.is_relative_to(root_resolved):
                    continue
                rel_parts = candidate_dir.relative_to(root_resolved).parts
                if rel_parts and rel_parts[0] in self._FORBIDDEN_ROOTS:
                    continue
                if dname in self._ignored_dirs:
                    continue
                kept_dirs.append(dname)
            dirnames[:] = kept_dirs

            for fname in sorted(filenames):
                candidate_file = (current_dir / fname).resolve()
                if not candidate_file.is_relative_to(root_resolved) or not candidate_file.is_file():
                    continue
                rel_parts = candidate_file.relative_to(root_resolved).parts
                rel_posix = PurePosixPath(*rel_parts).as_posix()
                if rel_parts[0] in self._FORBIDDEN_ROOTS or rel_posix in self._FORBIDDEN_FILES:
                    continue
                collected.append((candidate_file, rel_posix))
        collected.sort(key=lambda item: item[1])
        return collected

    def list_files(self, glob: str | None = None, limit: int = 200) -> dict[str, Any]:
        """List non-forbidden repository files optionally filtered by glob pattern."""

        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("limit must be an integer >= 1.")
        files = [rel_posix for _, rel_posix in self._iter_allowed_files()]
        if glob is not None:
            if not isinstance(glob, str) or not glob.strip():
                raise ValueError("glob must be a non-empty string when provided.")
            pattern = glob.strip().replace("\\", "/")
            if "/" in pattern:
                files = [f for f in files if fnmatch.fnmatchcase(f, pattern)]
            else:
                files = [f for f in files if fnmatch.fnmatchcase(PurePosixPath(f).name, pattern) or fnmatch.fnmatchcase(f, pattern)]
        return {
            "files": files[:limit],
            "total_matched": len(files),
            "truncated": len(files) > limit,
        }

    def grep_search(
        self,
        pattern: str,
        path: str | None = None,
        max_results: int = 50,
    ) -> dict[str, Any]:
        """Search non-forbidden repository files for regex `pattern`."""

        if not isinstance(pattern, str) or not pattern:
            raise ValueError("pattern must be a non-empty string.")
        if isinstance(max_results, bool) or not isinstance(max_results, int) or max_results < 1:
            raise ValueError("max_results must be an integer >= 1.")
        try:
            compiled = re.compile(pattern)
        except re.error as exc:
            raise ValueError(f"Invalid regex pattern {pattern!r}: {exc}") from exc

        search_root: Path | None = None
        if path is not None:
            search_root, rel_posix = _validate_relative_path(
                self.repo_root,
                path,
                forbidden_roots=self._FORBIDDEN_ROOTS,
                forbidden_files=self._FORBIDDEN_FILES,
                allow_root=True,
            )
            if not search_root.exists():
                raise FileNotFoundError(f"Path not found: {rel_posix}")

        matches: list[dict[str, Any]] = []
        truncated = False
        for file_path, rel_posix in self._iter_allowed_files(search_root):
            try:
                if (
                    self._max_file_bytes is not None
                    and file_path.stat().st_size > self._max_file_bytes
                ):
                    continue
                raw = file_path.read_bytes()
            except OSError:
                continue
            if b"\x00" in raw:
                continue
            text = raw.decode("utf-8", errors="replace")
            for line_no, line_text in enumerate(text.splitlines(), start=1):
                if compiled.search(line_text):
                    if len(matches) >= max_results:
                        truncated = True
                        break
                    matches.append({"path": rel_posix, "line": line_no, "text": line_text})
            if truncated:
                break

        return {
            "pattern": pattern,
            "matches": matches,
            "truncated": truncated,
        }

    def read_file(self, path: str, start_line: int = 1, end_line: int = 200) -> dict[str, Any]:
        """Read a line slice while blocking `.atlas/`, `.git/`, `CODEMAP.md`, and escapes."""

        target, rel_posix = _validate_relative_path(
            self.repo_root,
            path,
            forbidden_roots=self._FORBIDDEN_ROOTS,
            forbidden_files=self._FORBIDDEN_FILES,
        )
        return _read_lines_slice(target, rel_posix, start_line=start_line, end_line=end_line)
