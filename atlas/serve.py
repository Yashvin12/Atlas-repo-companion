"""Read-only MCP Serve over stdio backed by the Code Graph.

Serve implements the legacy MCP stdio lifecycle (2024-11-05 through
2025-06-18): newline-delimited JSON-RPC 2.0 on stdin/stdout, exactly the five
tools from ADR-0009, no writes, no shell, and no network. Diagnostics go to
stderr; stdout carries only MCP messages.
"""

from __future__ import annotations

import json
import sys
from collections import deque
from pathlib import Path
from typing import Any, BinaryIO, Literal

from atlas import __version__
from atlas.graph import (
    ENTRY_KINDS,
    MAX_CALL_DEPTH,
    is_edge_record,
    is_entry_record,
    is_symbol_record,
)

SUPPORTED_PROTOCOLS = ("2024-11-05", "2025-03-26", "2025-06-18")
LATEST_PROTOCOL = SUPPORTED_PROTOCOLS[-1]
GRAPH_RELATIVE_PATH = Path(".atlas") / "graph.json"
SHARD_RELATIVE_PREFIX = Path(".atlas") / "shards"

READ_ONLY_ANNOTATIONS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}

SYMBOL_QUERY_DESCRIPTION = "Exact symbol id, qualified name, or bare name."
DEPTH_SCHEMA = {
    "type": "integer",
    "minimum": 1,
    "maximum": MAX_CALL_DEPTH,
    "default": 1,
    "description": "Call depth, 1-3 (default 1).",
}

_TOOL_DEFINITIONS: tuple[dict, ...] = (
    {
        "name": "resolve_symbol",
        "description": (
            "Resolve an exact symbol id, qualified name, or bare name to a "
            "Code Graph symbol."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": SYMBOL_QUERY_DESCRIPTION,
                }
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "get_callers",
        "description": (
            "List the symbols that call a symbol, breadth-first up to the "
            "given depth (1-3)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "description": SYMBOL_QUERY_DESCRIPTION,
                },
                "depth": DEPTH_SCHEMA,
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "get_callees",
        "description": (
            "List the symbols a symbol calls, breadth-first up to the given "
            "depth (1-3)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "description": SYMBOL_QUERY_DESCRIPTION,
                },
                "depth": DEPTH_SCHEMA,
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "list_entries",
        "description": (
            "List every documented Entry grouped by kind with its target "
            "symbol."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "search_signatures",
        "description": (
            "Search rendered signatures by case-sensitive substring or "
            "prefix."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Text to find in rendered signatures.",
                },
                "mode": {
                    "type": "string",
                    "enum": ["substring", "prefix"],
                    "default": "substring",
                    "description": "Match mode (default substring).",
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
)

TOOL_NAMES = tuple(tool["name"] for tool in _TOOL_DEFINITIONS)


class GraphLoadError(Exception):
    """The on-disk Code Graph cannot be served."""


class InvalidParams(Exception):
    """JSON-RPC invalid params for one tool call."""


def _compact(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def _read_json(path: Path) -> Any:
    return json.loads(path.read_bytes().decode("utf-8"))


def _merge_shard_records(
    target: list[dict],
    records: list[Any],
    kind: str,
    source: str,
    validator,
) -> list[str]:
    warnings: list[str] = []
    existing = {
        record.get("id") for record in target if isinstance(record, dict)
    }
    bad = 0
    for record in records:
        if not validator(record):
            bad += 1
            continue
        # graph.json stays authoritative when the same id appears twice.
        if record["id"] not in existing:
            target.append(record)
            existing.add(record["id"])
    if bad:
        warnings.append(
            f"shard {source}: ignored {bad} malformed {kind} records"
        )
    return warnings


def _shard_within_layout(root: Path, relative: str) -> Path | None:
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts:
        return None
    prefix = SHARD_RELATIVE_PREFIX.parts
    if path.parts[: len(prefix)] != prefix or len(path.parts) <= len(prefix):
        return None
    try:
        shards_root = root.resolve() / SHARD_RELATIVE_PREFIX
        candidate = (root / path).resolve()
    except (OSError, RuntimeError):
        return None
    if candidate == shards_root or not candidate.is_relative_to(shards_root):
        return None
    return candidate


def _load_shards(root: Path, graph: dict) -> list[str]:
    warnings: list[str] = []
    shards = graph.get("shards", [])
    if not isinstance(shards, list):
        raise GraphLoadError("invalid code graph: shards must be a list")

    symbols = graph.setdefault("symbols", [])
    entries = graph.setdefault("entries", [])

    for shard in shards:
        if (
            not isinstance(shard, dict)
            or not isinstance(shard.get("path"), str)
            or not isinstance(shard.get("section"), str)
        ):
            warnings.append("ignored malformed shard index record")
            continue
        relative = shard["path"]
        shard_path = _shard_within_layout(root, relative)
        if shard_path is None:
            warnings.append(f"ignored shard outside the layout: {relative}")
            continue
        try:
            payload = _read_json(shard_path)
        except FileNotFoundError:
            warnings.append(f"shard missing: {relative}")
            continue
        except OSError as failure:
            warnings.append(
                f"shard unreadable: {relative}: "
                f"{failure.strerror or type(failure).__name__}"
            )
            continue
        except (UnicodeDecodeError, json.JSONDecodeError) as failure:
            warnings.append(f"shard invalid: {relative}: {failure}")
            continue
        if (
            not isinstance(payload, dict)
            or not isinstance(payload.get("records"), list)
            or payload.get("key") != shard.get("key")
            or payload.get("section") != shard.get("section")
        ):
            warnings.append(f"shard invalid: {relative}")
            continue

        section = payload["section"]
        if section == "signatures":
            warnings.extend(
                _merge_shard_records(
                    symbols,
                    payload["records"],
                    "signature",
                    relative,
                    is_symbol_record,
                )
            )
        elif section == "entries":
            warnings.extend(
                _merge_shard_records(
                    entries,
                    payload["records"],
                    "entry",
                    relative,
                    is_entry_record,
                )
            )
    return warnings


def load_graph(root: Path) -> tuple[dict, list[str]]:
    """Read the locked layout and merge spilled symbol and Entry records."""

    graph_path = root / GRAPH_RELATIVE_PATH
    display_path = GRAPH_RELATIVE_PATH.as_posix()
    if not graph_path.is_file():
        raise GraphLoadError(
            f"code graph not found ({display_path}); run atlas build first"
        )
    try:
        graph = _read_json(graph_path)
    except OSError as failure:
        raise GraphLoadError(
            f"cannot read {display_path}: "
            f"{failure.strerror or type(failure).__name__}"
        ) from failure
    except (UnicodeDecodeError, json.JSONDecodeError) as failure:
        raise GraphLoadError(f"invalid code graph: {failure}") from failure

    if not isinstance(graph, dict):
        raise GraphLoadError("invalid code graph: expected a JSON object")
    if graph.get("schema_version") != 1:
        raise GraphLoadError(
            "invalid code graph: unsupported schema_version "
            f"{graph.get('schema_version')!r}"
        )
    for key in ("symbols", "entries", "edges"):
        if not isinstance(graph.get(key), list):
            raise GraphLoadError(
                f"invalid code graph: missing {key} list"
            )
    if not all(is_symbol_record(record) for record in graph["symbols"]):
        raise GraphLoadError("invalid code graph: malformed symbol record")
    if not all(is_entry_record(record) for record in graph["entries"]):
        raise GraphLoadError("invalid code graph: malformed entry record")
    if not all(is_edge_record(record) for record in graph["edges"]):
        raise GraphLoadError("invalid code graph: malformed edge record")
    return graph, _load_shards(root, graph)


def _symbol_key(symbol: dict) -> tuple:
    return (
        symbol.get("path", ""),
        symbol.get("line", 0),
        symbol.get("qualified_name", ""),
        symbol.get("id", ""),
    )


def _candidate(symbol: dict) -> dict:
    return {
        "id": symbol.get("id"),
        "name": symbol.get("name"),
        "qualified_name": symbol.get("qualified_name"),
        "path": symbol.get("path"),
        "line": symbol.get("line"),
    }


class ServeGraph:
    """In-memory read-only indexes over the Code Graph."""

    def __init__(self, graph: dict) -> None:
        symbols = [
            symbol
            for symbol in graph["symbols"]
            if isinstance(symbol, dict) and isinstance(symbol.get("id"), str)
        ]
        self.symbols = sorted(symbols, key=_symbol_key)
        self.by_id = {symbol["id"]: symbol for symbol in self.symbols}
        self.by_qualified: dict[str, list[dict]] = {}
        self.by_name: dict[str, list[dict]] = {}
        for symbol in self.symbols:
            qualified = symbol.get("qualified_name")
            if isinstance(qualified, str):
                self.by_qualified.setdefault(qualified, []).append(symbol)
            name = symbol.get("name")
            if isinstance(name, str):
                self.by_name.setdefault(name, []).append(symbol)

        self.entries = sorted(
            (
                entry
                for entry in graph["entries"]
                if isinstance(entry, dict) and isinstance(entry.get("id"), str)
            ),
            key=lambda entry: (
                entry.get("kind", ""),
                entry.get("name", ""),
                entry.get("path", ""),
                entry.get("line", 0),
                entry.get("target") or "",
                entry["id"],
            ),
        )

        self.forward: dict[str, list[tuple[str, int]]] = {}
        self.backward: dict[str, list[tuple[str, int]]] = {}
        for edge in graph["edges"]:
            if not isinstance(edge, dict) or edge.get("kind") != "calls":
                continue
            source = edge.get("from")
            target = edge.get("to")
            line = edge.get("line", 0)
            if source not in self.by_id or target not in self.by_id:
                continue
            self.forward.setdefault(source, []).append((target, line))
            self.backward.setdefault(target, []).append((source, line))
        for adjacency in (self.forward, self.backward):
            for links in adjacency.values():
                links.sort(
                    key=lambda link: (
                        link[1],
                        _symbol_key(self.by_id[link[0]]),
                    )
                )

    def resolve(self, query: str) -> dict:
        symbol = self.by_id.get(query)
        if symbol is not None:
            return self._found(query, "id", symbol)
        qualified = self.by_qualified.get(query, [])
        if len(qualified) == 1:
            return self._found(query, "qualified_name", qualified[0])
        if qualified:
            return self._ambiguous(query, qualified)
        named = self.by_name.get(query, [])
        if len(named) == 1:
            return self._found(query, "name", named[0])
        if named:
            return self._ambiguous(query, named)
        return {
            "found": False,
            "query": query,
            "reason": "not_found",
            "candidates": [],
        }

    @staticmethod
    def _found(query: str, match: str, symbol: dict) -> dict:
        return {
            "found": True,
            "query": query,
            "match": match,
            "symbol": symbol,
        }

    def _ambiguous(self, query: str, matches: list[dict]) -> dict:
        return {
            "found": False,
            "query": query,
            "reason": "ambiguous",
            "candidates": [_candidate(symbol) for symbol in matches],
        }

    def traverse(
        self,
        query: str,
        direction: Literal["callers", "callees"],
        depth: int,
    ) -> dict:
        resolution = self.resolve(query)
        if not resolution["found"]:
            return {
                **resolution,
                "direction": direction,
                "depth": depth,
                "symbol": None,
                "nodes": [],
                "edges": [],
                "truncated": False,
            }

        root = resolution["symbol"]
        adjacency = self.forward if direction == "callees" else self.backward
        nodes = [{**root, "depth": 0}]
        edges: list[dict] = []
        edge_keys: set[tuple[str, str, int]] = set()
        seen = {root["id"]: 0}
        queue: deque[str] = deque([root["id"]])
        truncated = False

        while queue:
            current = queue.popleft()
            current_depth = seen[current]
            links = adjacency.get(current, [])
            if current_depth >= depth:
                if any(link[0] not in seen for link in links):
                    truncated = True
                continue
            next_depth = current_depth + 1
            for neighbour, line in links:
                # Only edges onto the next BFS level; back-edges and
                # same-level edges would not extend the walk.
                if neighbour in seen and seen[neighbour] != next_depth:
                    continue
                if neighbour not in seen:
                    seen[neighbour] = next_depth
                    queue.append(neighbour)
                    nodes.append(
                        {**self.by_id[neighbour], "depth": next_depth}
                    )
                start, end = (
                    (current, neighbour)
                    if direction == "callees"
                    else (neighbour, current)
                )
                key = (start, end, line)
                if key in edge_keys:
                    continue
                edge_keys.add(key)
                edges.append(
                    {
                        "from": start,
                        "to": end,
                        "line": line,
                        "depth": next_depth,
                    }
                )

        return {
            "found": True,
            "query": query,
            "direction": direction,
            "depth": depth,
            "symbol": root,
            "nodes": nodes,
            "edges": edges,
            "truncated": truncated,
        }

    def list_entries(self) -> dict:
        groups: dict[str, list[dict]] = {kind: [] for kind in ENTRY_KINDS}
        for entry in self.entries:
            item = dict(entry)
            target = entry.get("target")
            item["target_symbol"] = (
                self.by_id.get(target) if isinstance(target, str) else None
            )
            groups.setdefault(entry.get("kind", ""), []).append(item)
        return {"count": len(self.entries), "groups": groups}

    def search_signatures(self, query: str, mode: str) -> dict:
        if mode == "prefix":
            matches = [
                symbol
                for symbol in self.symbols
                if str(symbol.get("signature", "")).startswith(query)
            ]
        else:
            matches = [
                symbol
                for symbol in self.symbols
                if query in str(symbol.get("signature", ""))
            ]
        matches.sort(
            key=lambda symbol: (
                symbol.get("path", ""),
                symbol.get("line", 0),
                symbol.get("id", ""),
            )
        )
        return {
            "query": query,
            "mode": mode,
            "count": len(matches),
            "matches": matches,
        }


def _string_argument(arguments: dict, name: str) -> str:
    value = arguments.get(name)
    if not isinstance(value, str):
        raise InvalidParams(f"{name} must be a string")
    return value


def _depth_argument(arguments: dict) -> int:
    if "depth" not in arguments:
        return 1
    value = arguments["depth"]
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidParams("depth must be an integer")
    if value < 1 or value > MAX_CALL_DEPTH:
        raise InvalidParams(f"depth must be between 1 and {MAX_CALL_DEPTH}")
    return value


def _reject_extra(arguments: dict, allowed: set[str]) -> None:
    extra = sorted(set(arguments) - allowed)
    if extra:
        raise InvalidParams(f"unexpected argument: {extra[0]}")


def _resolve_symbol(graph: ServeGraph, arguments: dict) -> dict:
    _reject_extra(arguments, {"query"})
    return graph.resolve(_string_argument(arguments, "query"))


def _direction_tool(
    graph: ServeGraph,
    arguments: dict,
    direction: Literal["callers", "callees"],
) -> dict:
    _reject_extra(arguments, {"symbol", "depth"})
    query = _string_argument(arguments, "symbol")
    return graph.traverse(query, direction, _depth_argument(arguments))


def _get_callers(graph: ServeGraph, arguments: dict) -> dict:
    return _direction_tool(graph, arguments, "callers")


def _get_callees(graph: ServeGraph, arguments: dict) -> dict:
    return _direction_tool(graph, arguments, "callees")


def _list_entries(graph: ServeGraph, arguments: dict) -> dict:
    _reject_extra(arguments, set())
    return graph.list_entries()


def _search_signatures(graph: ServeGraph, arguments: dict) -> dict:
    _reject_extra(arguments, {"query", "mode"})
    query = _string_argument(arguments, "query")
    mode = arguments.get("mode", "substring")
    if mode not in ("substring", "prefix"):
        raise InvalidParams("mode must be substring or prefix")
    return graph.search_signatures(query, mode)


_TOOL_HANDLERS = {
    "resolve_symbol": _resolve_symbol,
    "get_callers": _get_callers,
    "get_callees": _get_callees,
    "list_entries": _list_entries,
    "search_signatures": _search_signatures,
}


def _error(identifier: Any, code: int, message: str) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": identifier,
        "error": {"code": code, "message": message},
    }


def _tool_result(value: dict) -> dict:
    text = _compact(value)
    return {
        "content": [{"type": "text", "text": text}],
        "structuredContent": value,
        "isError": False,
    }


def _initialize_result(params: Any) -> dict:
    requested = (
        params.get("protocolVersion") if isinstance(params, dict) else None
    )
    version = (
        requested if requested in SUPPORTED_PROTOCOLS else LATEST_PROTOCOL
    )
    return {
        "protocolVersion": version,
        "capabilities": {"tools": {"listChanged": False}},
        "serverInfo": {"name": "atlas", "version": __version__},
    }


def _dispatch(message: Any, graph: ServeGraph) -> dict | None:
    """Return one JSON-RPC response, or None for notifications."""

    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _error(None, -32600, "Invalid Request")
    is_notification = "id" not in message
    identifier = message.get("id")
    method = message.get("method")
    if not isinstance(method, str):
        if is_notification:
            return None
        return _error(identifier, -32600, "Invalid Request")
    if is_notification:
        # notifications/initialized, cancelled, and every other notification
        # are acknowledged by silence.
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": identifier,
            "result": _initialize_result(message.get("params")),
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": identifier, "result": {}}
    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": identifier,
            "result": {"tools": list(_TOOL_DEFINITIONS)},
        }
    if method == "tools/call":
        params = message.get("params")
        if not isinstance(params, dict):
            return _error(identifier, -32602, "Invalid params")
        name = params.get("name")
        arguments = params.get("arguments", {})
        if not isinstance(name, str) or name not in _TOOL_HANDLERS:
            return _error(identifier, -32602, "Invalid params")
        if not isinstance(arguments, dict):
            return _error(identifier, -32602, "Invalid params")
        try:
            value = _TOOL_HANDLERS[name](graph, arguments)
        except InvalidParams:
            return _error(identifier, -32602, "Invalid params")
        except Exception:  # never leak a traceback onto stdout/stderr
            return _error(identifier, -32603, "Internal error")
        return {
            "jsonrpc": "2.0",
            "id": identifier,
            "result": _tool_result(value),
        }
    return _error(identifier, -32601, "Method not found")


def _write(stdout: BinaryIO, message: dict) -> None:
    stdout.write(f"{_compact(message)}\n".encode("utf-8"))
    stdout.flush()


def serve_loop(graph: ServeGraph, stdin: BinaryIO, stdout: BinaryIO) -> int:
    for raw_line in stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            text = line.decode("utf-8")
        except UnicodeDecodeError:
            _write(stdout, _error(None, -32700, "Parse error"))
            continue
        try:
            message = json.loads(text)
        except json.JSONDecodeError:
            _write(stdout, _error(None, -32700, "Parse error"))
            continue
        response = _dispatch(message, graph)
        if response is not None:
            _write(stdout, response)
    return 0


def run_serve(path_argument: str) -> int:
    root = Path(path_argument)
    if not root.exists():
        print(
            f"atlas serve: root not found: {path_argument}",
            file=sys.stderr,
        )
        return 1
    if not root.is_dir():
        print(
            f"atlas serve: root is not a directory: {path_argument}",
            file=sys.stderr,
        )
        return 1

    try:
        graph, warnings = load_graph(root)
    except GraphLoadError as failure:
        print(f"atlas serve: {failure}", file=sys.stderr)
        return 1
    for warning in warnings:
        print(f"atlas serve: warning: {warning}", file=sys.stderr)

    try:
        indexes = ServeGraph(graph)
    except Exception:
        print(
            "atlas serve: invalid code graph: malformed records",
            file=sys.stderr,
        )
        return 1

    try:
        return serve_loop(indexes, sys.stdin.buffer, sys.stdout.buffer)
    except BrokenPipeError:
        return 0
