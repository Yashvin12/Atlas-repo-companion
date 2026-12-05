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
            "description": "Read CODEMAP.md (optional 1-indexed line range).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "start_line": {"type": "integer", "minimum": 1, "default": 1},
                    "end_line": {"type": "integer", "minimum": 1},
                },
                "required": [],
            },
        },
        {
            "name": "list_entries",
            "description": "List every documented Entry grouped by kind with its target symbol.",
            "inputSchema": {"type": "object", "properties": {}, "required": []},
        },
        {
            "name": "resolve_symbol",
            "description": "Resolve an exact symbol id, qualified name, or bare name.",
            "inputSchema": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
        {
            "name": "get_callers",
            "description": "List callers of a symbol breadth-first up to depth 1-3.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string"},
                    "depth": {"type": "integer", "minimum": 1, "maximum": 3, "default": 1},
                },
                "required": ["symbol"],
            },
        },
        {
            "name": "get_callees",
            "description": "List callees of a symbol breadth-first up to depth 1-3.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string"},
                    "depth": {"type": "integer", "minimum": 1, "maximum": 3, "default": 1},
                },
                "required": ["symbol"],
            },
        },
        {
            "name": "search_signatures",
            "description": "Search rendered signatures by substring or prefix.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "mode": {"type": "string", "enum": ["substring", "prefix"], "default": "substring"},
                },
                "required": ["query"],
            },
        },
        {
            "name": "read_file",
            "description": "Read a line slice from a repository file (`.atlas/` is forbidden).",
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

    def __init__(self, repo_root: Path | str) -> None:
        self.repo_root = Path(repo_root).resolve()
        self._proc: subprocess.Popen[bytes] | None = None
        self._stderr_file: IO[bytes] | None = None
        self._next_id = 1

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

    def list_entries(self) -> dict[str, Any]:
        """Forward `list_entries` to `atlas serve`."""

        return self._call_mcp_tool("list_entries", {})

    def resolve_symbol(self, query: str) -> dict[str, Any]:
        """Forward `resolve_symbol` to `atlas serve`."""

        return self._call_mcp_tool("resolve_symbol", {"query": query})

    def get_callers(self, symbol: str, depth: int = 1) -> dict[str, Any]:
        """Forward `get_callers` to `atlas serve`."""

        return self._call_mcp_tool("get_callers", {"symbol": symbol, "depth": depth})

    def get_callees(self, symbol: str, depth: int = 1) -> dict[str, Any]:
        """Forward `get_callees` to `atlas serve`."""

        return self._call_mcp_tool("get_callees", {"symbol": symbol, "depth": depth})

    def search_signatures(self, query: str, mode: str = "substring") -> dict[str, Any]:
        """Forward `search_signatures` to `atlas serve`."""

        return self._call_mcp_tool("search_signatures", {"query": query, "mode": mode})

    def read_codemap(self, start_line: int = 1, end_line: int | None = None) -> dict[str, Any]:
        """Read `CODEMAP.md` from `repo_root`."""

        target, rel_posix = _validate_relative_path(self.repo_root, "CODEMAP.md", forbidden_roots=(".atlas",))
        return _read_lines_slice(target, rel_posix, start_line=start_line, end_line=end_line)

    def read_file(self, path: str, start_line: int = 1, end_line: int = 200) -> dict[str, Any]:
        """Read a line slice from a repository file while blocking `.atlas/` and escapes."""

        target, rel_posix = _validate_relative_path(self.repo_root, path, forbidden_roots=(".atlas",))
        return _read_lines_slice(target, rel_posix, start_line=start_line, end_line=end_line)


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

    def __init__(self, repo_root: Path | str) -> None:
        self.repo_root = Path(repo_root).resolve()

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
