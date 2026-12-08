"""Offline deterministic build orchestration.

Discovery, parsing, resolution, CODEMAP rendering, and the locked on-disk
layout live here. No network, no LLM, no timestamps, no absolute paths.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

from atlas import __version__
from atlas.codemap import render_codemap
from atlas.graph import (
    SCHEMA_VERSION,
    Binding,
    CallSite,
    CapFailure,
    ImportRecord,
    ParsedFile,
    ParseFailure,
    TopologyEntry,
    graph_hash,
    pretty_json,
    shard_payload,
)
from atlas.opaque import extract_imports
from atlas.parse_python import parse_python

IGNORED_DIRS = {
    ".git",
    ".atlas",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    "dist",
    "build",
    "site",
    "coverage",
    "target",
    ".next",
    "vendor",
    ".agents",
    "atlas-bundle",
}

LANGUAGES = {
    ".py": ("python", "python"),
    ".pyi": ("python", "python"),
    ".pyw": ("python", "python"),
    ".ts": ("typescript", "ts"),
    ".mts": ("typescript", "ts"),
    ".cts": ("typescript", "ts"),
    ".tsx": ("typescript", "ts"),
    ".js": ("javascript", "ts"),
    ".jsx": ("javascript", "ts"),
    ".mjs": ("javascript", "ts"),
    ".cjs": ("javascript", "ts"),
}

OPAQUE_LANGUAGES = {
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".hh": "cpp",
    ".rb": "ruby",
}

# Any remaining code language is still an Opaque File, per ADR-0003. The map
# only improves the label; unknown suffixes fall back to the suffix itself.
OPAQUE_LANGUAGE_NAMES = {
    ".php": "php",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".swift": "swift",
    ".scala": "scala",
    ".sc": "scala",
    ".cs": "csharp",
    ".fs": "fsharp",
    ".fsx": "fsharp",
    ".vb": "vb",
    ".pl": "perl",
    ".pm": "perl",
    ".lua": "lua",
    ".r": "r",
    ".dart": "dart",
    ".ex": "elixir",
    ".exs": "elixir",
    ".erl": "erlang",
    ".hrl": "erlang",
    ".hs": "haskell",
    ".clj": "clojure",
    ".cljs": "clojure",
    ".cljc": "clojure",
    ".sh": "shell",
    ".bash": "shell",
    ".zsh": "shell",
    ".fish": "shell",
    ".ps1": "powershell",
    ".vue": "vue",
    ".svelte": "svelte",
    ".sql": "sql",
    ".zig": "zig",
    ".nim": "nim",
    ".jl": "julia",
    ".groovy": "groovy",
    ".sol": "solidity",
    ".proto": "protobuf",
    ".graphql": "graphql",
    ".gql": "graphql",
}

# Non-code artifacts stay in Topology only; they are not Opaque Files.
NON_CODE_SUFFIXES = {
    ".md",
    ".markdown",
    ".mdx",
    ".rst",
    ".txt",
    ".adoc",
    ".org",
    ".json",
    ".jsonc",
    ".json5",
    ".yaml",
    ".yml",
    ".toml",
    ".ini",
    ".cfg",
    ".conf",
    ".properties",
    ".lock",
    ".csv",
    ".tsv",
    ".xml",
    ".html",
    ".htm",
    ".css",
    ".scss",
    ".sass",
    ".less",
    ".svg",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".bmp",
    ".tiff",
    ".pdf",
    ".woff",
    ".woff2",
    ".ttf",
    ".otf",
    ".eot",
    ".mp3",
    ".mp4",
    ".webm",
    ".wav",
    ".zip",
    ".gz",
    ".tar",
    ".jar",
    ".whl",
    ".pyc",
    ".pyo",
    ".so",
    ".dll",
    ".exe",
    ".dylib",
    ".bin",
    ".dat",
    ".db",
    ".sqlite",
    ".map",
    ".log",
    ".diff",
    ".patch",
}

TS_EXTENSIONS = (
    ".ts",
    ".tsx",
    ".d.ts",
    ".mts",
    ".cts",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
)
TS_INDEX_EXTENSIONS = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
JS_TO_TS = (
    (".js", (".ts", ".tsx")),
    (".jsx", (".tsx",)),
    (".mjs", (".mts",)),
    (".cjs", (".cts",)),
)


def _sort_paths(paths: list[str]) -> list[str]:
    return sorted(paths, key=lambda item: item.encode("utf-8"))


def discover(root: Path) -> list[str]:
    """Sorted repo-relative POSIX paths, excluding ignored directories."""

    discovered: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        kept = []
        for name in dirnames:
            full = Path(dirpath) / name
            if name in IGNORED_DIRS or full.is_symlink():
                continue
            kept.append(name)
        dirnames[:] = sorted(kept, key=lambda item: item.encode("utf-8"))
        for name in filenames:
            full = Path(dirpath) / name
            if full.is_symlink():
                continue
            relative = full.relative_to(root).as_posix()
            if relative in {".git", "CODEMAP.md"}:
                continue
            discovered.append(relative)
    return _sort_paths(discovered)


def _content_source_sha(root: Path, paths: list[str]) -> str:
    digest = hashlib.sha256()
    for relative in paths:
        file_digest = hashlib.sha256((root / relative).read_bytes()).hexdigest()
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(file_digest.encode("ascii"))
    return f"sha256:{digest.hexdigest()}"


def source_sha(root: Path, paths: list[str]) -> str:
    if (root / ".git").exists():
        try:
            result = subprocess.run(
                ["git", "-C", str(root), "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
        except OSError:
            result = None
        if result is not None and result.returncode == 0:
            sha = result.stdout.strip()
            if sha:
                return sha
    return _content_source_sha(root, paths)


def _normalize_text(data: bytes) -> str:
    text = data.decode("utf-8")
    if text.startswith("\ufeff"):
        text = text[1:]
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _line_count(text: str) -> int:
    if not text:
        return 0
    return text.count("\n") + (0 if text.endswith("\n") else 1)


def _suffix(path: str) -> str:
    name = path.rsplit("/", 1)[-1]
    if name.endswith(".d.ts"):
        return ".ts"
    return Path(name).suffix.lower()


def _opaque_parsed(
    path: str,
    language: str,
    lines: int,
    text: str,
    reason: str | None = None,
) -> ParsedFile:
    return ParsedFile(
        path=path,
        language=language,
        family="opaque",
        lines=lines,
        opaque=True,
        unparseable=reason is not None,
        reason=reason,
        imports=extract_imports(language, text),
    )


def _parse_files(
    root: Path, paths: list[str]
) -> tuple[list[ParsedFile], list[TopologyEntry], list[str]]:
    parsed: list[ParsedFile] = []
    topology: list[TopologyEntry] = []
    warnings: list[str] = []

    for relative in paths:
        data = (root / relative).read_bytes()
        binary = b"\0" in data[:8192]
        suffix = _suffix(relative)
        if suffix in LANGUAGES:
            language, family = LANGUAGES[suffix]
            topology.append(TopologyEntry(relative, language, binary))
            if binary:
                continue
            try:
                text = _normalize_text(data)
            except UnicodeDecodeError:
                warnings.append(f"{relative}: encoding error; marked Opaque")
                parsed.append(
                    _opaque_parsed(
                        relative,
                        language,
                        _line_count(data.decode("utf-8", errors="replace")),
                        data.decode("utf-8", errors="replace"),
                        reason="encoding_error",
                    )
                )
                continue
            try:
                if family == "python":
                    parsed_file = parse_python(relative, text)
                else:
                    from atlas.parse_typescript import parse_typescript

                    parsed_file = parse_typescript(relative, text, suffix)
            except ParseFailure as failure:
                location = f"line {failure.line}: " if failure.line else ""
                warnings.append(f"{relative}: {location}{failure.detail}")
                parsed.append(
                    _opaque_parsed(
                        relative,
                        language,
                        _line_count(text),
                        text,
                        reason="parse_error",
                    )
                )
                continue
            except Exception as failure:  # never fail the whole build on one file
                detail = " ".join(str(failure).split()) or type(failure).__name__
                detail = detail.replace(str(root), "<root>")[:200]
                warnings.append(f"{relative}: parse failed: {detail}")
                parsed.append(
                    _opaque_parsed(
                        relative,
                        language,
                        _line_count(text),
                        text,
                        reason="parse_error",
                    )
                )
                continue
            parsed.append(parsed_file)
        elif suffix in OPAQUE_LANGUAGES:
            language = OPAQUE_LANGUAGES[suffix]
            topology.append(TopologyEntry(relative, language, binary))
            if binary:
                continue
            text = data.decode("utf-8", errors="replace")
            parsed.append(
                _opaque_parsed(relative, language, _line_count(text), text)
            )
        elif suffix and suffix not in NON_CODE_SUFFIXES:
            language = OPAQUE_LANGUAGE_NAMES.get(suffix, suffix.lstrip("."))
            topology.append(TopologyEntry(relative, language, binary))
            if binary:
                continue
            text = data.decode("utf-8", errors="replace")
            parsed.append(
                _opaque_parsed(relative, language, _line_count(text), text)
            )
        else:
            topology.append(TopologyEntry(relative, None, binary))

    return parsed, topology, warnings


def _python_modules(parsed: list[ParsedFile]) -> dict[str, str]:
    modules: dict[str, str] = {}
    package_dirs: set[str] = set()
    py_entries: list[tuple[list[str], str]] = []
    for parsed_file in parsed:
        if parsed_file.family != "python":
            continue
        parts = parsed_file.path.split("/")
        filename = parts[-1]
        stem = filename.rsplit(".", 1)[0]
        if stem == "__init__":
            module_parts = parts[:-1]
            if module_parts:
                package_dirs.add("/".join(module_parts))
        else:
            module_parts = [*parts[:-1], stem]
        py_entries.append((module_parts, parsed_file.path))
        modules.setdefault(".".join(module_parts), parsed_file.path)

    # Support monorepo / source-root layouts (e.g. backend/app/..., src/pkg/...)
    # by indexing unambiguous aliases stripped of leading non-package directories.
    aliases: dict[str, set[str]] = {}
    for module_parts, path in py_entries:
        dir_parts = path.split("/")[:-1]
        for idx in range(1, len(dir_parts) + 1):
            prefix = "/".join(dir_parts[:idx])
            if prefix in package_dirs:
                break
            stripped = module_parts[idx:]
            if not stripped:
                continue
            alias = ".".join(stripped)
            if alias not in modules:
                aliases.setdefault(alias, set()).add(path)

    for alias, paths in aliases.items():
        if len(paths) == 1:
            modules[alias] = next(iter(paths))
    return modules


def _python_relative_key(current_path: str, module: str) -> str:
    dots = len(module) - len(module.lstrip("."))
    rest = module[dots:]
    base = current_path.split("/")[:-1]
    drop = max(0, dots - 1)
    if drop:
        base = base[:-drop] if drop <= len(base) else []
    return ".".join([*base, *([rest] if rest else [])])


def _resolve_python_module(
    current_path: str, module: str, modules: dict[str, str]
) -> str | None:
    if not module:
        return None
    key = (
        _python_relative_key(current_path, module)
        if module.startswith(".")
        else module
    )
    return modules.get(key)


def _resolve_python_member(
    current_path: str, module: str, name: str, modules: dict[str, str]
) -> str | None:
    if module.startswith("."):
        key = _python_relative_key(current_path, module)
        candidate = f"{key}.{name}" if key else name
    else:
        candidate = f"{module}.{name}"
    return modules.get(candidate)


def _resolve_ts_module(
    current_path: str, module: str, ts_files: set[str]
) -> str | None:
    if not module.startswith("."):
        return None
    base = os.path.normpath(
        os.path.join(os.path.dirname(current_path), module)
    ).replace("\\", "/")
    if base.startswith(".."):
        return None
    candidates: list[str] = []
    if any(base.endswith(extension) for extension in TS_EXTENSIONS):
        candidates.append(base)
        for javascript, replacements in JS_TO_TS:
            if base.endswith(javascript):
                stem = base[: -len(javascript)]
                candidates.extend(stem + replacement for replacement in replacements)
                break
    else:
        candidates.extend(base + extension for extension in TS_EXTENSIONS)
        candidates.extend(
            f"{base}/index{extension}" for extension in TS_INDEX_EXTENSIONS
        )
    for candidate in candidates:
        if candidate in ts_files:
            return candidate
    return None


def _module_maps(parsed: list[ParsedFile]) -> tuple[dict[str, str], set[str]]:
    return _python_modules(parsed), {
        parsed_file.path
        for parsed_file in parsed
        if parsed_file.family == "ts"
    }


def _resolve_imports(
    parsed: list[ParsedFile],
    python_modules: dict[str, str],
    ts_files: set[str],
) -> None:
    for parsed_file in parsed:
        resolved: list[ImportRecord] = []
        for record in parsed_file.imports:
            if parsed_file.family == "python":
                target = _resolve_python_module(
                    parsed_file.path, record.module, python_modules
                )
            elif parsed_file.family == "ts":
                target = _resolve_ts_module(
                    parsed_file.path, record.module, ts_files
                )
            else:
                target = None
            resolved.append(
                ImportRecord(
                    module=record.module,
                    names=record.names,
                    line=record.line,
                    resolved=f"file:{target}" if target else None,
                )
            )
        parsed_file.imports = resolved


def _binding_target(
    parsed_file: ParsedFile,
    binding: Binding,
    python_modules: dict[str, str],
    ts_files: set[str],
) -> str | None:
    if parsed_file.family == "python":
        if binding.name:
            member = _resolve_python_member(
                parsed_file.path, binding.module, binding.name, python_modules
            )
            if member is not None:
                return member
        return _resolve_python_module(
            parsed_file.path, binding.module, python_modules
        )
    if parsed_file.family == "ts":
        return _resolve_ts_module(parsed_file.path, binding.module, ts_files)
    return None


def _default_targets(entries: list[dict]) -> dict[str, str]:
    targets: dict[str, str] = {}
    for entry in entries:
        if (
            entry["kind"] == "export"
            and entry["name"] == "default"
            and entry["target"]
        ):
            targets.setdefault(entry["path"], entry["target"])
    return targets


def _resolve_calls(
    parsed: list[ParsedFile],
    python_modules: dict[str, str],
    ts_files: set[str],
    entries: list[dict],
) -> tuple[list[dict], list[dict]]:
    by_path = {parsed_file.path: parsed_file for parsed_file in parsed}
    by_id = {
        symbol["id"]: symbol
        for parsed_file in parsed
        for symbol in parsed_file.symbols
    }
    by_name_family: dict[tuple[str, str], list[dict]] = {}
    for parsed_file in parsed:
        for symbol in parsed_file.symbols:
            if symbol["kind"] == "method":
                continue
            by_name_family.setdefault(
                (parsed_file.family, symbol["name"]), []
            ).append(symbol)
    defaults = _default_targets(entries)

    calls: dict[tuple[str, str, int], dict] = {}
    data_flow: dict[tuple, dict] = {}

    for parsed_file in parsed:
        if parsed_file.family not in ("python", "ts"):
            continue
        for call in parsed_file.calls:
            resolved = _resolve_call(
                parsed_file,
                call,
                by_id,
                by_path,
                by_name_family,
                python_modules,
                ts_files,
                defaults,
            )
            if resolved is None:
                continue
            callee = resolved[0]
            caller = by_id[call.caller_id]
            callee_symbol = by_id[callee]
            if parsed_file.family != by_path[callee_symbol["path"]].family:
                continue
            key = (call.caller_id, callee, call.line)
            calls.setdefault(
                key,
                {
                    "kind": "calls",
                    "from": call.caller_id,
                    "to": callee,
                    "line": call.line,
                },
            )
            if callee_symbol["path"] == caller["path"]:
                flow_key = (
                    caller["path"],
                    call.caller_id,
                    callee,
                    call.line,
                    call.arguments,
                )
                data_flow.setdefault(
                    flow_key,
                    {
                        "path": caller["path"],
                        "caller": call.caller_id,
                        "callee": callee,
                        "arguments": list(call.arguments),
                        "line": call.line,
                    },
                )

    return list(calls.values()), list(data_flow.values())


def _resolve_binding_candidates(
    parsed_file: ParsedFile,
    bindings: list[Binding],
    call_name: str,
    *,
    by_path: dict[str, ParsedFile],
    python_modules: dict[str, str],
    ts_files: set[str],
    defaults: dict[str, str] | None = None,
    kinds: set[str] | None = None,
    via_receiver: bool = False,
) -> list[str]:
    """Return unique candidate symbol IDs across all bindings for one local name."""

    candidates: list[str] = []
    seen: set[str] = set()
    for binding in bindings:
        target = _binding_target(parsed_file, binding, python_modules, ts_files)
        if target is None:
            continue
        if (
            not via_receiver
            and binding.name == "default"
            and defaults
            and target in defaults
        ):
            symbol_id = defaults[target]
            if symbol_id not in seen:
                seen.add(symbol_id)
                candidates.append(symbol_id)
            continue
        imported_name = call_name if via_receiver else (binding.name or call_name)
        for symbol in by_path[target].symbols:
            if symbol["name"] == imported_name and (
                kinds is None or symbol["kind"] in kinds
            ):
                symbol_id = symbol["id"]
                if symbol_id not in seen:
                    seen.add(symbol_id)
                    candidates.append(symbol_id)
    return candidates


def _resolve_call(
    parsed_file: ParsedFile,
    call: CallSite,
    by_id: dict[str, dict],
    by_path: dict[str, ParsedFile],
    by_name_family: dict[tuple[str, str], list[dict]],
    python_modules: dict[str, str],
    ts_files: set[str],
    defaults: dict[str, str],
):
    caller = by_id[call.caller_id]
    if call.receiver in ("self", "cls", "this"):
        qualified = caller["qualified_name"]
        if "." in qualified:
            owner = qualified.rsplit(".", 1)[0]
            candidates = [
                symbol
                for symbol in parsed_file.symbols
                if symbol["qualified_name"] == f"{owner}.{call.name}"
            ]
            if len(candidates) == 1:
                return candidates[0]["id"], "same-class"
        return None

    if call.receiver is not None:
        classes = [
            symbol
            for symbol in parsed_file.symbols
            if symbol["kind"] == "class" and symbol["name"] == call.receiver
        ]
        if len(classes) == 1:
            owner = classes[0]["qualified_name"]
            candidates = [
                symbol
                for symbol in parsed_file.symbols
                if symbol["qualified_name"] == f"{owner}.{call.name}"
            ]
            if len(candidates) == 1:
                return candidates[0]["id"], "same-class"
        bindings = parsed_file.bindings.get(call.receiver)
        if not bindings and "." in call.receiver:
            bindings = parsed_file.bindings.get(call.receiver.split(".", 1)[0])
        if bindings:
            candidates = _resolve_binding_candidates(
                parsed_file,
                bindings,
                call.name,
                by_path=by_path,
                python_modules=python_modules,
                ts_files=ts_files,
                via_receiver=True,
            )
            if len(candidates) == 1:
                return candidates[0], "import"
        return None

    kinds = {"class"} if call.kind == "new" else None
    same_file = [
        symbol
        for symbol in parsed_file.symbols
        if symbol["name"] == call.name
        and symbol["kind"] != "method"
        and (kinds is None or symbol["kind"] in kinds)
    ]
    if len(same_file) == 1:
        return same_file[0]["id"], "same-file"
    if len(same_file) > 1:
        return None

    bindings = parsed_file.bindings.get(call.name)
    if bindings:
        candidates = _resolve_binding_candidates(
            parsed_file,
            bindings,
            call.name,
            by_path=by_path,
            python_modules=python_modules,
            ts_files=ts_files,
            defaults=defaults,
            kinds=kinds,
        )
        if len(candidates) == 1:
            return candidates[0], "import"
        if len(candidates) > 1:
            return None

    if call.kind == "new":
        return None
    candidates = [
        symbol
        for symbol in by_name_family.get(
            (parsed_file.family, call.name), []
        )
        if symbol["kind"] != "method"
    ]
    if len(candidates) == 1:
        return candidates[0]["id"], "unique-name"
    return None


def _finalize_entries(raw_entries: list[dict]) -> list[dict]:
    unique: dict[tuple, dict] = {}
    for entry in raw_entries:
        key = (
            entry["kind"],
            entry["name"],
            entry["target"],
            entry["path"],
            entry["line"],
        )
        unique.setdefault(key, entry)
    ordered = sorted(
        unique.values(),
        key=lambda entry: (
            entry["kind"],
            entry["name"],
            entry["path"],
            entry["line"],
            entry["target"] or "",
        ),
    )
    used: set[str] = set()
    entries: list[dict] = []
    for entry in ordered:
        identifier = f"entry:{entry['kind']}:{entry['name']}"
        if identifier in used:
            identifier = f"{identifier}@{entry['path']}:{entry['line']}"
        while identifier in used:
            identifier += "+"
        used.add(identifier)
        entries.append(
            {
                "id": identifier,
                "kind": entry["kind"],
                "name": entry["name"],
                "target": entry["target"],
                "path": entry["path"],
                "line": entry["line"],
            }
        )
    return entries


def _edge_key(edge: dict) -> tuple:
    return (
        edge["kind"],
        edge["from"],
        edge["to"],
        edge.get("line", 0),
    )


def _assemble_graph(
    parsed: list[ParsedFile], source: str
) -> dict:
    entries = _finalize_entries(
        [entry for parsed_file in parsed for entry in parsed_file.entries]
    )
    python_modules, ts_files = _module_maps(parsed)
    _resolve_imports(parsed, python_modules, ts_files)
    calls, data_flow = _resolve_calls(
        parsed, python_modules, ts_files, entries
    )

    files: list[dict] = []
    symbols: list[dict] = []
    edges: list[dict] = []
    for parsed_file in sorted(parsed, key=lambda item: item.path.encode("utf-8")):
        symbol_ids = sorted(symbol["id"] for symbol in parsed_file.symbols)
        record = {
            "id": f"file:{parsed_file.path}",
            "path": parsed_file.path,
            "language": parsed_file.language,
            "opaque": parsed_file.opaque,
            "symbols": symbol_ids,
            "imports": [
                {
                    "module": imported.module,
                    "names": list(imported.names),
                    "line": imported.line,
                    "resolved": imported.resolved,
                }
                for imported in sorted(
                    parsed_file.imports,
                    key=lambda item: (item.line, item.module),
                )
            ],
            "lines": parsed_file.lines,
        }
        if parsed_file.unparseable:
            record["unparseable"] = True
            if parsed_file.reason:
                record["reason"] = parsed_file.reason
        files.append(record)
        for symbol in parsed_file.symbols:
            symbols.append(symbol)
            edges.append(
                {
                    "kind": "defines",
                    "from": record["id"],
                    "to": symbol["id"],
                }
            )
        for imported in parsed_file.imports:
            edges.append(
                {
                    "kind": "imports",
                    "from": record["id"],
                    "to": imported.resolved or f"module:{imported.module}",
                    "line": imported.line,
                }
            )

    edges.extend(calls)
    deduped_edges: dict[tuple, dict] = {}
    for edge in edges:
        deduped_edges.setdefault(_edge_key(edge), edge)
    edges = sorted(deduped_edges.values(), key=_edge_key)

    deduped_flow: dict[tuple, dict] = {}
    for record in data_flow:
        key = (
            record["path"],
            record["caller"],
            record["callee"],
            record["line"],
            tuple(record["arguments"]),
        )
        deduped_flow.setdefault(key, record)
    data_flow = sorted(
        deduped_flow.values(),
        key=lambda record: (
            record["path"],
            record["caller"],
            record["line"],
            record["callee"],
            tuple(record["arguments"]),
        ),
    )

    symbols.sort(
        key=lambda symbol: (
            symbol["path"],
            symbol["line"],
            symbol["qualified_name"],
            symbol["id"],
        )
    )
    files.sort(key=lambda record: record["path"].encode("utf-8"))

    graph = {
        "schema_version": SCHEMA_VERSION,
        "atlas_version": __version__,
        "source_sha": source,
        "files": files,
        "symbols": symbols,
        "entries": entries,
        "edges": edges,
        "data_flow": data_flow,
        "shards": [],
    }
    graph["graph_hash"] = graph_hash(graph)
    return graph


def _write_outputs(
    root: Path,
    graph: dict,
    codemap_text: str,
    shards: list[dict],
) -> None:
    atlas_dir = root / ".atlas"
    shard_dir = atlas_dir / "shards"
    atlas_dir.mkdir(parents=True, exist_ok=True)
    if shard_dir.exists():
        for stale in shard_dir.iterdir():
            if stale.is_file():
                stale.unlink()
    if shards:
        shard_dir.mkdir(parents=True, exist_ok=True)
        for shard in shards:
            (shard_dir / f"{shard['key']}.json").write_bytes(
                pretty_json(shard_payload(shard))
            )
    (atlas_dir / "graph.json").write_bytes(pretty_json(graph))
    (root / "CODEMAP.md").write_bytes(codemap_text.encode("utf-8"))


def run_build(path_argument: str) -> int:
    root = Path(path_argument)
    if not root.exists():
        print(f"atlas build: root not found: {path_argument}", file=sys.stderr)
        return 1
    if not root.is_dir():
        print(
            f"atlas build: root is not a directory: {path_argument}",
            file=sys.stderr,
        )
        return 1
    root = root.resolve()

    try:
        paths = discover(root)
        source = source_sha(root, paths)
        parsed, topology, warnings = _parse_files(root, paths)
        for warning in warnings:
            print(f"atlas build: warning: {warning}", file=sys.stderr)
        graph = _assemble_graph(parsed, source)
        text, shards = render_codemap(graph, topology)
        graph["shards"] = [
            {
                "key": shard["key"],
                "path": f".atlas/shards/{shard['key']}.json",
                "section": shard["section"],
                "file": shard["file"],
                "records": len(shard["records"]),
            }
            for shard in shards
        ]
        graph["graph_hash"] = graph_hash(graph)
        text, shards = render_codemap(graph, topology)
        _write_outputs(root, graph, text, shards)
    except CapFailure:
        print(
            "atlas build: CODEMAP.md cannot fit within the line/byte cap",
            file=sys.stderr,
        )
        return 1
    except OSError as failure:
        print(f"atlas build: {failure}", file=sys.stderr)
        return 1

    capped = f" capped with {len(shards)} shards" if shards else " within cap"
    print(
        f"atlas build: {len(graph['files'])} files, "
        f"{len(graph['symbols'])} symbols, {len(graph['entries'])} entries; "
        f"CODEMAP.md{capped}",
        flush=True,
    )
    return 0
