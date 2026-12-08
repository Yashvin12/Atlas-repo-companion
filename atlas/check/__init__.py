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


def _check_broken_paths(root: Path, recorded_files: list[dict]) -> list[dict]:
    findings: list[dict] = []
    for record in recorded_files:
        rel_path = record["path"]
        if not (root / rel_path).is_file():
            findings.append(
                {
                    "gate": "paths",
                    "path": rel_path,
                    "message": f"broken path: {rel_path} does not exist",
                }
            )
    return findings


def _check_stale_signatures(
    root: Path,
    recorded_files: list[dict],
    recorded_symbols: list[dict],
) -> list[dict]:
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

    findings: list[dict] = []
    for sym in recorded_symbols:
        sym_id = sym["id"]
        if sym_id in current_sigs and current_sigs[sym_id] != sym["signature"]:
            findings.append(
                {
                    "gate": "signatures",
                    "symbol_id": sym_id,
                    "path": sym.get("path"),
                    "line": sym.get("line"),
                    "recorded_signature": sym["signature"],
                    "current_signature": current_sigs[sym_id],
                    "message": (
                        f"stale signature: {sym_id} "
                        f"(recorded {sym['signature']!r}, current {current_sigs[sym_id]!r})"
                    ),
                }
            )
    return findings


def _check_skill_triggers(root: Path) -> tuple[list[dict], list[str]]:
    findings: list[dict] = []
    warnings: list[str] = []
    skills_dir = root / "skills"
    if not skills_dir.is_dir():
        warnings.append("no skills/ directory found; skipping trigger checks")
        return findings, warnings

    skill_files = sorted(skills_dir.glob("*/SKILL.md"))
    if not skill_files:
        warnings.append("no skills/*/SKILL.md files found")
        return findings, warnings

    for skill_file in skill_files:
        rel = skill_file.relative_to(root).as_posix()
        try:
            lines = skill_file.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError) as failure:
            findings.append(
                {
                    "gate": "triggers",
                    "path": rel,
                    "message": f"broken trigger: cannot read {rel}: {_error_detail(failure)}",
                }
            )
            continue
        if not lines or not lines[0].startswith("Trigger:"):
            findings.append(
                {
                    "gate": "triggers",
                    "path": rel,
                    "message": f"broken trigger: {rel} missing one-line 'Trigger:' header",
                }
            )
            continue
        trigger_value = lines[0][len("Trigger:"):].strip()
        if not trigger_value:
            findings.append(
                {
                    "gate": "triggers",
                    "path": rel,
                    "message": f"broken trigger: {rel} has empty 'Trigger:' header",
                }
            )
            continue
        body = "\n".join(lines[1:]).strip()
        if not body:
            findings.append(
                {
                    "gate": "triggers",
                    "path": rel,
                    "message": f"broken trigger: {rel} has no skill body",
                }
            )
    return findings, warnings


def _check_shard_drift(
    root: Path,
    shards: list[dict],
    fresh_hash: str,
    recorded_hash: str | None = None,
) -> list[dict]:
    for shard in shards:
        rel_shard = f".atlas/shards/{shard['key']}.json"
        shard_path = root / ".atlas" / "shards" / f"{shard['key']}.json"
        if not shard_path.is_file():
            return [
                {
                    "gate": "drift",
                    "path": rel_shard,
                    "recorded_hash": recorded_hash,
                    "current_hash": fresh_hash,
                    "message": f"drift: missing Graph Shard {rel_shard}",
                }
            ]
        expected_payload = shard_payload(shard)
        try:
            actual_bytes = shard_path.read_bytes()
        except OSError as failure:
            return [
                {
                    "gate": "drift",
                    "path": rel_shard,
                    "recorded_hash": recorded_hash,
                    "current_hash": fresh_hash,
                    "message": (
                        f"drift: cannot read Graph Shard {rel_shard}: "
                        f"{_error_detail(failure)}"
                    ),
                }
            ]
        if actual_bytes != pretty_json(expected_payload):
            return [
                {
                    "gate": "drift",
                    "path": rel_shard,
                    "recorded_hash": recorded_hash,
                    "current_hash": fresh_hash,
                    "message": (
                        f"drift: Graph Shard {rel_shard} is out of date with HEAD "
                        f"graph hash {fresh_hash}"
                    ),
                }
            ]
    return []


def _check_drift(
    root: Path, codemap_path: Path, recorded_graph: dict
) -> tuple[list[dict], str | None]:
    if not codemap_path.is_file():
        return (
            [
                {
                    "gate": "drift",
                    "path": "CODEMAP.md",
                    "recorded_hash": recorded_graph.get("graph_hash"),
                    "current_hash": None,
                    "message": "drift: CODEMAP.md is missing",
                }
            ],
            None,
        )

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
        return (
            [
                {
                    "gate": "drift",
                    "path": "CODEMAP.md",
                    "recorded_hash": recorded_graph.get("graph_hash"),
                    "current_hash": fresh_hash,
                    "message": f"drift: cannot read CODEMAP.md: {_error_detail(failure)}",
                }
            ],
            fresh_hash,
        )
    if actual_codemap != expected_codemap or recorded_graph.get("graph_hash") != fresh_hash:
        return (
            [
                {
                    "gate": "drift",
                    "path": "CODEMAP.md",
                    "recorded_hash": recorded_graph.get("graph_hash"),
                    "current_hash": fresh_hash,
                    "message": f"drift: CODEMAP.md is out of date with HEAD graph hash {fresh_hash}",
                }
            ],
            fresh_hash,
        )
    shard_findings = _check_shard_drift(
        root, expected_shards, fresh_hash, recorded_graph.get("graph_hash")
    )
    return shard_findings, fresh_hash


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


def check_repository(
    root: Path | str,
    *,
    include_drift_always: bool = False,
) -> dict:
    """Run the 4-gate Check validator and return a structured report."""

    root_path = Path(root).resolve()
    graph_path = root_path / ".atlas" / "graph.json"
    codemap_path = root_path / "CODEMAP.md"

    if not graph_path.is_file():
        return {
            "ok": False,
            "built": False,
            "recorded_hash": None,
            "current_hash": None,
            "warnings": [],
            "errors": ["drift: .atlas/graph.json is missing"],
            "gates": [
                {"id": "paths", "label": "Broken Paths", "status": "skipped", "findings": []},
                {"id": "signatures", "label": "Stale Signatures", "status": "skipped", "findings": []},
                {"id": "triggers", "label": "Skill Triggers", "status": "skipped", "findings": []},
                {
                    "id": "drift",
                    "label": "CODEMAP Drift",
                    "status": "fail",
                    "findings": [
                        {
                            "gate": "drift",
                            "path": ".atlas/graph.json",
                            "message": "drift: .atlas/graph.json is missing",
                        }
                    ],
                },
            ],
        }

    recorded_graph, load_error = _load_recorded_graph(graph_path)
    if load_error is not None or recorded_graph is None:
        return {
            "ok": False,
            "built": False,
            "recorded_hash": None,
            "current_hash": None,
            "warnings": [],
            "errors": [load_error or "invalid .atlas/graph.json"],
            "gates": [
                {"id": "paths", "label": "Broken Paths", "status": "skipped", "findings": []},
                {"id": "signatures", "label": "Stale Signatures", "status": "skipped", "findings": []},
                {"id": "triggers", "label": "Skill Triggers", "status": "skipped", "findings": []},
                {
                    "id": "drift",
                    "label": "CODEMAP Drift",
                    "status": "fail",
                    "findings": [
                        {
                            "gate": "drift",
                            "path": ".atlas/graph.json",
                            "message": load_error or "invalid .atlas/graph.json",
                        }
                    ],
                },
            ],
        }

    recorded_files = recorded_graph["files"]
    recorded_symbols = recorded_graph["symbols"]
    recorded_hash = recorded_graph.get("graph_hash")

    path_findings = _check_broken_paths(root_path, recorded_files)
    sig_findings = _check_stale_signatures(root_path, recorded_files, recorded_symbols)
    trigger_findings, warnings = _check_skill_triggers(root_path)

    prior_errors = bool(path_findings or sig_findings or trigger_findings)
    current_hash: str | None = recorded_hash
    if not prior_errors or include_drift_always:
        drift_findings, fresh_hash = _check_drift(root_path, codemap_path, recorded_graph)
        if fresh_hash is not None:
            current_hash = fresh_hash
        drift_status = "fail" if drift_findings else "pass"
    else:
        drift_findings = []
        drift_status = "skipped"

    gates = [
        {
            "id": "paths",
            "label": "Broken Paths",
            "status": "fail" if path_findings else "pass",
            "findings": path_findings,
        },
        {
            "id": "signatures",
            "label": "Stale Signatures",
            "status": "fail" if sig_findings else "pass",
            "findings": sig_findings,
        },
        {
            "id": "triggers",
            "label": "Skill Triggers",
            "status": "fail" if trigger_findings else ("warn" if warnings else "pass"),
            "findings": trigger_findings,
            "warnings": warnings,
        },
        {
            "id": "drift",
            "label": "CODEMAP Drift",
            "status": drift_status,
            "findings": drift_findings,
        },
    ]

    all_findings = [*path_findings, *sig_findings, *trigger_findings, *drift_findings]
    return {
        "ok": len(all_findings) == 0,
        "built": True,
        "recorded_hash": recorded_hash,
        "current_hash": current_hash,
        "warnings": warnings,
        "errors": [item["message"] for item in all_findings],
        "gates": gates,
    }


def run_check(path_argument: str) -> int:
    """Run the 4-gate Check validator on the repository at `path_argument`."""

    root = Path(path_argument)
    if not root.exists():
        print(f"atlas check: root not found: {path_argument}", file=sys.stderr)
        return 1
    if not root.is_dir():
        print(f"atlas check: root is not a directory: {path_argument}", file=sys.stderr)
        return 1

    report = check_repository(root, include_drift_always=False)
    for warning in report["warnings"]:
        print(f"atlas check: warning: {warning}", file=sys.stderr)

    if not report["ok"]:
        for error in report["errors"]:
            print(f"atlas check: {error}", file=sys.stderr)
        return 1

    print("atlas check: ok (paths, signatures, triggers, drift)")
    return 0
