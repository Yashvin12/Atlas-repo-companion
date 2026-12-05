"""Code Graph records, canonical JSON, and hashing.

The graph is deliberately plain dictionaries so every record has exactly one
on-disk shape. Parsers return :class:`ParsedFile` values; the build finaliser
turns them into the locked ``graph.json`` schema.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

SCHEMA_VERSION = 1

# ADR-0007 caps call chains at depth 3; Serve exposes the same maximum.
MAX_CALL_DEPTH = 3

# Documented Entry kinds, in CODEMAP rendering order.
ENTRY_KINDS = ("cli", "route", "export")


@dataclass(frozen=True)
class ImportRecord:
    """One import statement, with an optional resolved repo file."""

    module: str
    names: tuple[str, ...]
    line: int
    resolved: str | None = None


@dataclass(frozen=True)
class Binding:
    """A local name introduced by an import.

    ``name`` is the imported member; ``None`` means the local name refers to
    the module/namespace itself.
    """

    module: str
    name: str | None = None
    namespace: bool = False


@dataclass(frozen=True)
class CallSite:
    """A call expression found inside a named symbol body."""

    caller_id: str
    name: str
    line: int
    arguments: tuple[str, ...]
    receiver: str | None = None
    kind: str = "call"


@dataclass
class ParsedFile:
    """Everything one parsed source file contributes to the graph."""

    path: str
    language: str
    family: str
    lines: int
    opaque: bool = False
    unparseable: bool = False
    reason: str | None = None
    imports: list[ImportRecord] = field(default_factory=list)
    bindings: dict[str, list[Binding]] = field(default_factory=dict)
    symbols: list[dict] = field(default_factory=list)
    calls: list[CallSite] = field(default_factory=list)
    entries: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class TopologyEntry:
    """A discovered file as it appears in CODEMAP topology."""

    path: str
    language: str | None
    binary: bool = False


class ParseFailure(Exception):
    """A supported file that tree-sitter could not parse cleanly."""

    def __init__(self, detail: str, line: int | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        self.line = line


class CapFailure(Exception):
    """CODEMAP cannot be made to fit even after every spill step."""


def collapse_whitespace(text: str) -> str:
    """Collapse whitespace outside quoted spans to single spaces."""

    out: list[str] = []
    quote: str | None = None
    pending = False
    index = 0
    while index < len(text):
        char = text[index]
        if quote is not None:
            if char in "\r\n":
                out.append(" ")
                index += 1
                continue
            out.append(char)
            if char == "\\" and index + 1 < len(text):
                out.append(text[index + 1])
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if char in "'\"`":
            if pending and out:
                out.append(" ")
            pending = False
            quote = char
            out.append(char)
        elif char.isspace():
            pending = True
        else:
            if pending and out:
                out.append(" ")
            pending = False
            out.append(char)
        index += 1
    return "".join(out).strip()


def symbol_record(
    *,
    path: str,
    kind: str,
    name: str,
    qualified_name: str,
    line: int,
    end_line: int,
    signature: str,
    exported: bool = False,
    decorators: tuple[str, ...] = (),
) -> dict:
    return {
        "id": f"symbol:{path}#{qualified_name}",
        "kind": kind,
        "name": name,
        "qualified_name": qualified_name,
        "path": path,
        "line": line,
        "end_line": end_line,
        "signature": signature,
        "exported": exported,
        "decorators": list(decorators),
    }


def is_symbol_record(record: object) -> bool:
    """Return whether a value has the required Code Graph symbol fields."""

    return (
        isinstance(record, dict)
        and _is_text(record.get("id"))
        and _is_text(record.get("kind"))
        and _is_text(record.get("name"))
        and _is_text(record.get("qualified_name"))
        and _is_text(record.get("path"))
        and _is_integer(record.get("line"))
        and _is_integer(record.get("end_line"))
        and _is_text(record.get("signature"))
        and isinstance(record.get("exported"), bool)
        and isinstance(record.get("decorators"), list)
    )


def is_entry_record(record: object) -> bool:
    """Return whether a value has the required Code Graph Entry fields."""

    return (
        isinstance(record, dict)
        and _is_text(record.get("id"))
        and _is_text(record.get("kind"))
        and _is_text(record.get("name"))
        and _is_text(record.get("path"))
        and _is_integer(record.get("line"))
        and (record.get("target") is None or _is_text(record.get("target")))
    )


def is_edge_record(record: object) -> bool:
    """Return whether a value has the required Code Graph edge fields."""

    if (
        not isinstance(record, dict)
        or record.get("kind") not in ("defines", "imports", "calls")
        or not _is_text(record.get("from"))
        or not _is_text(record.get("to"))
    ):
        return False
    if record["kind"] in ("imports", "calls"):
        return _is_integer(record.get("line"))
    return True


def _is_text(value: object) -> bool:
    return isinstance(value, str)


def _is_integer(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def end_line(node) -> int:
    """Tree-sitter end points are exclusive; column 0 means previous line."""

    point = node.end_point
    return point.row + (1 if point.column > 0 else 0)


def canonical_json(value: object) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def graph_hash(graph: dict) -> str:
    payload = {key: value for key, value in graph.items() if key != "graph_hash"}
    digest = hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def pretty_json(value: object) -> bytes:
    text = json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False)
    return (text + "\n").encode("utf-8")


def shard_payload(shard: dict) -> dict:
    """Return the canonical on-disk payload for one Graph Shard."""

    return {
        "schema_version": SCHEMA_VERSION,
        "key": shard["key"],
        "section": shard["section"],
        "file": shard["file"],
        "records": shard["records"],
    }
