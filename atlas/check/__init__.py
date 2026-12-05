"""Atlas Check: 4-gate validator for paths, signatures, skill triggers, and Drift."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from atlas.build import _assemble_graph, _parse_files, discover, source_sha
from atlas.codemap import render_codemap
from atlas.graph import graph_hash, pretty_json, shard_payload


def _error_detail(failure: Exception) -> str:
    if isinstance(failure, OSError):
        return failure.strerror or type(failure).__name__
    return str(failure)


def _check_broken_paths(root: Path, recorded_files: list[dict]) -> list[str]:
    errors: list[str] = []
    for record in recorded_files:
        rel_path = record["path"]
        if not (root / rel_path).is_file():
            errors.append(f"broken path: {rel_path} does not exist")
    return errors


def _check_stale_signatures(
    root: Path,
    recorded_files: list[dict],
    recorded_symbols: list[dict],
) -> list[str]:
    existing_paths = [
        record["path"]
        for record in recorded_files
        if (root / record["path"]).is_file()
    ]
    if not existing_paths:
        return []

    parsed, _, _ = _parse_files(root, existing_paths)
    current_graph = _assemble_graph(parsed, "")
    current_sigs = {
        sym["id"]: sym["signature"]
        for sym in current_graph["symbols"]
    }

    errors: list[str] = []
    for sym in recorded_symbols:
        sym_id = sym["id"]
        if sym_id in current_sigs and current_sigs[sym_id] != sym["signature"]:
            errors.append(
                f"stale signature: {sym_id} "
                f"(recorded {sym['signature']!r}, current {current_sigs[sym_id]!r})"
            )
    return errors


def _check_skill_triggers(root: Path) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    skills_dir = root / "skills"
    if not skills_dir.is_dir():
        warnings.append("no skills/ directory found; skipping trigger checks")
        return errors, warnings

    skill_files = sorted(skills_dir.glob("*/SKILL.md"))
    if not skill_files:
        warnings.append("no skills/*/SKILL.md files found")
        return errors, warnings

    for skill_file in skill_files:
        rel = skill_file.relative_to(root).as_posix()
        try:
            lines = skill_file.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError) as failure:
            errors.append(
                f"broken trigger: cannot read {rel}: {_error_detail(failure)}"
            )
            continue
        if not lines or not lines[0].startswith("Trigger:"):
            errors.append(f"broken trigger: {rel} missing one-line 'Trigger:' header")
            continue
        trigger_value = lines[0][len("Trigger:"):].strip()
        if not trigger_value:
            errors.append(f"broken trigger: {rel} has empty 'Trigger:' header")
            continue
        body = "\n".join(lines[1:]).strip()
        if not body:
            errors.append(f"broken trigger: {rel} has no skill body")
    return errors, warnings


def _check_shard_drift(root: Path, shards: list[dict], fresh_hash: str) -> list[str]:
    for shard in shards:
        rel_shard = f".atlas/shards/{shard['key']}.json"
        shard_path = root / ".atlas" / "shards" / f"{shard['key']}.json"
        if not shard_path.is_file():
            return [f"drift: missing Graph Shard {rel_shard}"]
        expected_payload = shard_payload(shard)
        try:
            actual_bytes = shard_path.read_bytes()
        except OSError as failure:
            return [
                f"drift: cannot read Graph Shard {rel_shard}: "
                f"{_error_detail(failure)}"
            ]
        if actual_bytes != pretty_json(expected_payload):
            return [
                f"drift: Graph Shard {rel_shard} is out of date with HEAD "
                f"graph hash {fresh_hash}"
            ]
    return []


def _check_drift(root: Path, codemap_path: Path, recorded_graph: dict) -> list[str]:
    if not codemap_path.is_file():
        return ["drift: CODEMAP.md is missing"]

    paths = discover(root)
    source = source_sha(root, paths)
    parsed, topology, _ = _parse_files(root, paths)
    fresh_graph = _assemble_graph(parsed, source)
    _, shards = render_codemap(fresh_graph, topology)
    fresh_graph["shards"] = [
        {
            "key": shard["key"],
            "path": f".atlas/shards/{shard['key']}.json",
            "section": shard["section"],
            "file": shard["file"],
            "records": len(shard["records"]),
        }
        for shard in shards
    ]
    fresh_hash = graph_hash(fresh_graph)
    fresh_graph["graph_hash"] = fresh_hash
    expected_codemap, expected_shards = render_codemap(fresh_graph, topology)

    try:
        actual_codemap = codemap_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as failure:
        return [f"drift: cannot read CODEMAP.md: {_error_detail(failure)}"]
    if actual_codemap != expected_codemap or recorded_graph.get("graph_hash") != fresh_hash:
        return [
            f"drift: CODEMAP.md is out of date with HEAD graph hash {fresh_hash}"
        ]
    return _check_shard_drift(root, expected_shards, fresh_hash)


def _load_recorded_graph(graph_path: Path) -> tuple[dict | None, str | None]:
    try:
        recorded_graph = json.loads(graph_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as failure:
        return None, f"invalid .atlas/graph.json: {_error_detail(failure)}"

    if not isinstance(recorded_graph, dict):
        return None, "invalid .atlas/graph.json: expected a JSON object"
    recorded_files = recorded_graph.get("files")
    if not isinstance(recorded_files, list) or not all(
        isinstance(item, dict) and isinstance(item.get("path"), str)
        for item in recorded_files
    ):
        return None, "invalid .atlas/graph.json: files must be a list of file records"
    recorded_symbols = recorded_graph.get("symbols")
    if not isinstance(recorded_symbols, list) or not all(
        isinstance(item, dict)
        and isinstance(item.get("id"), str)
        and isinstance(item.get("signature"), str)
        for item in recorded_symbols
    ):
        return None, "invalid .atlas/graph.json: symbols must be a list of symbol records"
    return recorded_graph, None


def run_check(path_argument: str) -> int:
    """Run the 4-gate Check validator on the repository at `path_argument`."""

    root = Path(path_argument)
    if not root.exists():
        print(f"atlas check: root not found: {path_argument}", file=sys.stderr)
        return 1
    if not root.is_dir():
        print(f"atlas check: root is not a directory: {path_argument}", file=sys.stderr)
        return 1
    root = root.resolve()

    graph_path = root / ".atlas" / "graph.json"
    codemap_path = root / "CODEMAP.md"
    if not graph_path.is_file():
        print("atlas check: drift: .atlas/graph.json is missing", file=sys.stderr)
        return 1

    recorded_graph, load_error = _load_recorded_graph(graph_path)
    if load_error is not None or recorded_graph is None:
        print(f"atlas check: {load_error}", file=sys.stderr)
        return 1
    recorded_files = recorded_graph["files"]
    recorded_symbols = recorded_graph["symbols"]

    errors: list[str] = []
    errors.extend(_check_broken_paths(root, recorded_files))
    errors.extend(_check_stale_signatures(root, recorded_files, recorded_symbols))
    trigger_errors, warnings = _check_skill_triggers(root)
    errors.extend(trigger_errors)
    if not errors:
        errors.extend(_check_drift(root, codemap_path, recorded_graph))

    for warning in warnings:
        print(f"atlas check: warning: {warning}", file=sys.stderr)

    if errors:
        for error in errors:
            print(f"atlas check: {error}", file=sys.stderr)
        return 1

    print("atlas check: ok (paths, signatures, triggers, drift)")
    return 0
