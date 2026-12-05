"""Black-box acceptance tests for `atlas serve`.

Every test copies a committed fixture (or generates one) into `tmp_path`,
runs `atlas build` and then `atlas serve` as subprocesses, and inspects only
stdio, exit codes, and files on disk. Atlas internals are never imported.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.support import (
    EXPECTED_VERSION,
    copy_fixture,
    run_atlas,
    run_serve_session,
)

TOOL_NAMES = [
    "resolve_symbol",
    "get_callers",
    "get_callees",
    "list_entries",
    "search_signatures",
]

READ_ONLY_ANNOTATIONS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}

# Checked-in protocol fixture: request in, exact JSON-RPC response out. Only
# regenerate after an intentional protocol change, and review the diff.
GOLDEN = (
    Path(__file__).resolve().parent
    / "golden"
    / "serve"
    / "python_repo_session.json"
)


def request(identifier, method: str, params: dict | None = None) -> dict:
    message = {"jsonrpc": "2.0", "id": identifier, "method": method}
    if params is not None:
        message["params"] = params
    return message


def notification(method: str, params: dict | None = None) -> dict:
    message = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        message["params"] = params
    return message


def tool_call(identifier, name: str, arguments: dict | None = None) -> dict:
    params = {"name": name}
    if arguments is not None:
        params["arguments"] = arguments
    return request(identifier, "tools/call", params)


def messages(result) -> list[dict]:
    """Every stdout line must be one JSON object; no banner or diagnostics."""

    assert result.stdout == "" or result.stdout.endswith("\n")
    return [
        json.loads(line)
        for line in result.stdout.splitlines()
        if line.strip()
    ]


def built_python_repo(tmp_path: Path) -> Path:
    root = copy_fixture(tmp_path, "python_repo")
    result = run_atlas("build", cwd=root)
    assert result.returncode == 0, result.stderr
    return root


def graph(root: Path) -> dict:
    return json.loads(
        (root / ".atlas" / "graph.json").read_text(encoding="utf-8")
    )


def symbols(root: Path) -> dict[str, dict]:
    return {symbol["id"]: symbol for symbol in graph(root)["symbols"]}


def structured(response: dict) -> dict:
    result = response["result"]
    assert result["isError"] is False
    assert result["content"][0]["type"] == "text"
    text = result["content"][0]["text"]
    assert json.loads(text) == result["structuredContent"]
    return result["structuredContent"]


def serve_one(root: Path, tool: str, arguments: dict | None) -> dict:
    result = run_serve_session([tool_call(1, tool, arguments)], cwd=root)
    assert result.returncode == 0, result.stderr
    payload = messages(result)
    assert len(payload) == 1
    assert "error" not in payload[0], payload[0]
    return structured(payload[0])


def test_resolve_symbol_matches_id_then_qualified_name_then_bare_name(tmp_path):
    root = built_python_repo(tmp_path)
    expected = symbols(root)

    by_id = serve_one(root, "resolve_symbol", {"query": "symbol:app.py#run"})
    assert by_id == {
        "found": True,
        "query": "symbol:app.py#run",
        "match": "id",
        "symbol": expected["symbol:app.py#run"],
    }

    by_qualified = serve_one(
        root, "resolve_symbol", {"query": "Counter.increment"}
    )
    assert by_qualified["match"] == "qualified_name"
    assert (
        by_qualified["symbol"]
        == expected["symbol:util.py#Counter.increment"]
    )

    # A method's bare name differs from its qualified name, so this exercises
    # the final tier of the documented id -> qualified_name -> name order.
    by_name = serve_one(root, "resolve_symbol", {"query": "increment"})
    assert by_name["match"] == "name"
    assert by_name["symbol"] == expected["symbol:util.py#Counter.increment"]


def test_resolve_unknown_symbol_is_structured_not_found(tmp_path):
    root = built_python_repo(tmp_path)

    missing = serve_one(root, "resolve_symbol", {"query": "does_not_exist"})
    assert missing == {
        "found": False,
        "query": "does_not_exist",
        "reason": "not_found",
        "candidates": [],
    }


def test_ambiguous_bare_name_returns_candidates_without_edges(tmp_path):
    root = tmp_path / "ambiguous_repo"
    root.mkdir()
    for module in ("alpha", "beta"):
        (root / f"{module}.py").write_text(
            "def shared(value: int) -> int:\n    return value\n",
            encoding="utf-8",
        )
    build = run_atlas("build", cwd=root)
    assert build.returncode == 0, build.stderr

    result = run_serve_session(
        [
            tool_call(1, "resolve_symbol", {"query": "shared"}),
            tool_call(2, "get_callees", {"symbol": "shared"}),
        ],
        cwd=root,
    )

    assert result.returncode == 0, result.stderr
    payload = messages(result)
    ambiguous = structured(payload[0])
    assert ambiguous["found"] is False
    assert ambiguous["reason"] == "ambiguous"
    assert [candidate["id"] for candidate in ambiguous["candidates"]] == [
        "symbol:alpha.py#shared",
        "symbol:beta.py#shared",
    ]
    assert all(
        set(candidate) == {"id", "name", "qualified_name", "path", "line"}
        for candidate in ambiguous["candidates"]
    )
    assert "symbol" not in ambiguous

    traversal = structured(payload[1])
    assert traversal["found"] is False
    assert traversal["reason"] == "ambiguous"
    assert traversal["direction"] == "callees"
    assert traversal["depth"] == 1
    assert traversal["symbol"] is None
    assert traversal["nodes"] == []
    assert traversal["edges"] == []
    assert traversal["truncated"] is False


def test_get_callers_defaults_to_one_hop(tmp_path):
    root = built_python_repo(tmp_path)
    expected = symbols(root)

    callers = serve_one(root, "get_callers", {"symbol": "run"})

    assert callers["found"] is True
    assert callers["query"] == "run"
    assert callers["direction"] == "callers"
    assert callers["depth"] == 1
    assert callers["symbol"] == expected["symbol:app.py#run"]
    assert callers["nodes"] == [
        {**expected["symbol:app.py#run"], "depth": 0},
        {**expected["symbol:app.py#main"], "depth": 1},
    ]
    assert callers["edges"] == [
        {
            "from": "symbol:app.py#main",
            "to": "symbol:app.py#run",
            "line": 49,
            "depth": 1,
        }
    ]
    assert callers["truncated"] is False


def test_parallel_call_sites_return_every_edge_but_one_node(tmp_path):
    root = tmp_path / "parallel_calls_repo"
    root.mkdir()
    (root / "calls.py").write_text(
        "def run() -> None:\n"
        "    pass\n"
        "\n"
        "\n"
        "def main() -> None:\n"
        "    run()\n"
        "    run()\n",
        encoding="utf-8",
    )
    build = run_atlas("build", cwd=root)
    assert build.returncode == 0, build.stderr

    callees = serve_one(root, "get_callees", {"symbol": "main", "depth": 1})
    assert [node["id"] for node in callees["nodes"]] == [
        "symbol:calls.py#main",
        "symbol:calls.py#run",
    ]
    assert callees["edges"] == [
        {
            "from": "symbol:calls.py#main",
            "to": "symbol:calls.py#run",
            "line": 6,
            "depth": 1,
        },
        {
            "from": "symbol:calls.py#main",
            "to": "symbol:calls.py#run",
            "line": 7,
            "depth": 1,
        },
    ]

    callers = serve_one(root, "get_callers", {"symbol": "run", "depth": 1})
    assert [node["id"] for node in callers["nodes"]] == [
        "symbol:calls.py#run",
        "symbol:calls.py#main",
    ]
    assert callers["edges"] == [
        {
            "from": "symbol:calls.py#main",
            "to": "symbol:calls.py#run",
            "line": 6,
            "depth": 1,
        },
        {
            "from": "symbol:calls.py#main",
            "to": "symbol:calls.py#run",
            "line": 7,
            "depth": 1,
        },
    ]


def test_get_callees_one_hop_and_depth_two(tmp_path):
    root = built_python_repo(tmp_path)
    expected = symbols(root)

    one_hop = serve_one(root, "get_callees", {"symbol": "run", "depth": 1})
    assert one_hop["depth"] == 1
    assert [
        (node["id"], node["depth"]) for node in one_hop["nodes"]
    ] == [
        ("symbol:app.py#run", 0),
        ("symbol:app.py#add", 1),
        ("symbol:util.py#Counter", 1),
        ("symbol:app.py#level1", 1),
    ]
    assert one_hop["edges"] == [
        {
            "from": "symbol:app.py#run",
            "to": "symbol:app.py#add",
            "line": 43,
            "depth": 1,
        },
        {
            "from": "symbol:app.py#run",
            "to": "symbol:util.py#Counter",
            "line": 44,
            "depth": 1,
        },
        {
            "from": "symbol:app.py#run",
            "to": "symbol:app.py#level1",
            "line": 45,
            "depth": 1,
        },
    ]
    assert one_hop["truncated"] is True

    two_hops = serve_one(root, "get_callees", {"symbol": "run", "depth": 2})
    assert [(node["id"], node["depth"]) for node in two_hops["nodes"]] == [
        ("symbol:app.py#run", 0),
        ("symbol:app.py#add", 1),
        ("symbol:util.py#Counter", 1),
        ("symbol:app.py#level1", 1),
        ("symbol:util.py#helper", 2),
        ("symbol:app.py#level2", 2),
    ]
    assert two_hops["edges"][-2:] == [
        {
            "from": "symbol:app.py#add",
            "to": "symbol:util.py#helper",
            "line": 17,
            "depth": 2,
        },
        {
            "from": "symbol:app.py#level1",
            "to": "symbol:app.py#level2",
            "line": 33,
            "depth": 2,
        },
    ]
    assert two_hops["truncated"] is True
    assert two_hops["nodes"][0] == {
        **expected["symbol:app.py#run"],
        "depth": 0,
    }


def test_get_callees_depth_three_reaches_the_limit_and_marks_truncation(tmp_path):
    root = built_python_repo(tmp_path)

    deepest = serve_one(root, "get_callees", {"symbol": "run", "depth": 3})

    assert deepest["depth"] == 3
    assert [(node["id"], node["depth"]) for node in deepest["nodes"]] == [
        ("symbol:app.py#run", 0),
        ("symbol:app.py#add", 1),
        ("symbol:util.py#Counter", 1),
        ("symbol:app.py#level1", 1),
        ("symbol:util.py#helper", 2),
        ("symbol:app.py#level2", 2),
        ("symbol:app.py#level3", 3),
    ]
    assert deepest["truncated"] is True
    assert deepest["edges"][-1] == {
        "from": "symbol:app.py#level2",
        "to": "symbol:app.py#level3",
        "line": 29,
        "depth": 3,
    }
    assert "symbol:app.py#level4" not in {
        edge["to"] for edge in deepest["edges"]
    }


def test_unknown_call_target_is_structured_not_found_with_no_edges(tmp_path):
    root = built_python_repo(tmp_path)

    missing = serve_one(
        root, "get_callers", {"symbol": "not_a_symbol", "depth": 2}
    )

    assert missing == {
        "found": False,
        "query": "not_a_symbol",
        "reason": "not_found",
        "candidates": [],
        "direction": "callers",
        "depth": 2,
        "symbol": None,
        "nodes": [],
        "edges": [],
        "truncated": False,
    }


def test_invalid_arguments_are_json_rpc_invalid_params(tmp_path):
    root = built_python_repo(tmp_path)
    invalid_calls = [
        tool_call(1, "get_callers", {"symbol": "run", "depth": 0}),
        tool_call(2, "get_callees", {"symbol": "run", "depth": 4}),
        tool_call(3, "get_callees", {"symbol": "run", "depth": "2"}),
        tool_call(4, "resolve_symbol", {}),
        tool_call(5, "search_signatures", {"query": "def", "mode": "regex"}),
        tool_call(6, "list_entries", {"extra": True}),
    ]

    result = run_serve_session(invalid_calls, cwd=root)

    assert result.returncode == 0, result.stderr
    payload = messages(result)
    assert [message["id"] for message in payload] == [1, 2, 3, 4, 5, 6]
    assert {message["error"]["code"] for message in payload} == {-32602}


def test_list_entries_returns_every_entry_grouped_by_kind(tmp_path):
    root = built_python_repo(tmp_path)
    expected_entries = graph(root)["entries"]
    expected_symbols = symbols(root)

    payload = serve_one(root, "list_entries", {})

    assert payload["count"] == len(expected_entries) == 4
    assert set(payload["groups"]) == {"cli", "route", "export"}
    grouped = [
        item
        for kind in ("cli", "route", "export")
        for item in payload["groups"][kind]
    ]
    assert {item["id"] for item in grouped} == {
        entry["id"] for entry in expected_entries
    }
    by_id = {entry["id"]: entry for entry in expected_entries}
    for item in grouped:
        entry = by_id[item["id"]]
        assert item["target"] == entry["target"]
        assert item["target_symbol"] == expected_symbols[entry["target"]]
    assert [
        item["name"] for item in payload["groups"]["export"]
    ] == ["add", "run"]
    assert [item["name"] for item in payload["groups"]["cli"]] == ["run"]
    assert [
        item["name"] for item in payload["groups"]["route"]
    ] == ["GET /health"]


def test_list_entries_keeps_unresolved_targets_null(tmp_path):
    root = copy_fixture(tmp_path, "typescript_repo")
    assert run_atlas("build", cwd=root).returncode == 0

    payload = serve_one(root, "list_entries", {})

    point = next(
        item
        for item in payload["groups"]["export"]
        if item["name"] == "Point"
    )
    assert point["target"] is None
    assert point["target_symbol"] is None


def test_search_signatures_substring_prefix_and_empty_results(tmp_path):
    root = built_python_repo(tmp_path)
    expected = graph(root)["symbols"]

    substring = serve_one(root, "search_signatures", {"query": "def "})
    expected_substring = sorted(
        (symbol for symbol in expected if "def " in symbol["signature"]),
        key=lambda symbol: (symbol["path"], symbol["line"], symbol["id"]),
    )
    assert substring == {
        "query": "def ",
        "mode": "substring",
        "count": len(expected_substring),
        "matches": expected_substring,
    }
    assert substring["count"] == 11

    prefix = serve_one(
        root, "search_signatures", {"query": "def level", "mode": "prefix"}
    )
    assert [
        symbol["id"] for symbol in prefix["matches"]
    ] == [
        "symbol:app.py#level4",
        "symbol:app.py#level3",
        "symbol:app.py#level2",
        "symbol:app.py#level1",
    ]
    assert prefix["mode"] == "prefix"

    empty = serve_one(root, "search_signatures", {"query": "zzz_no_match"})
    assert empty == {
        "query": "zzz_no_match",
        "mode": "substring",
        "count": 0,
        "matches": [],
    }

    case_sensitive = serve_one(root, "search_signatures", {"query": "DEF ADD"})
    assert case_sensitive["count"] == 0


def _tree_snapshot(root: Path) -> dict[str, str]:
    snapshot: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            name
            for name in dirnames
            if name not in {"__pycache__", ".pytest_cache"}
        )
        for name in sorted(filenames):
            path = Path(dirpath) / name
            relative = path.relative_to(root).as_posix()
            snapshot[relative] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
    return snapshot


def test_serve_session_performs_no_filesystem_writes(tmp_path):
    root = built_python_repo(tmp_path)
    before = _tree_snapshot(root)

    result = run_serve_session(
        [
            request(1, "initialize", {"protocolVersion": "2025-06-18"}),
            notification("notifications/initialized"),
            tool_call(2, "list_entries"),
            tool_call(3, "search_signatures", {"query": "def"}),
            tool_call(4, "get_callees", {"symbol": "run", "depth": 3}),
        ],
        cwd=root,
    )

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert _tree_snapshot(root) == before


def test_malformed_graph_fails_with_one_clean_line(tmp_path):
    root = tmp_path / "broken_graph"
    (root / ".atlas").mkdir(parents=True)
    (root / ".atlas" / "graph.json").write_text(
        '{"schema_version": 1, "symbols": [',
        encoding="utf-8",
    )

    result = run_serve_session([], cwd=root)

    assert result.returncode == 1
    assert result.stdout == ""
    assert "Traceback" not in result.stderr
    lines = [line for line in result.stderr.splitlines() if line.strip()]
    assert len(lines) == 1, result.stderr
    assert lines[0].startswith("atlas serve: ")


def test_malformed_graph_records_fail_with_one_clean_line(tmp_path):
    root = tmp_path / "bad_records"
    (root / ".atlas").mkdir(parents=True)
    (root / ".atlas" / "graph.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "symbols": [{"id": "symbol:app.py#broken"}],
                "entries": [],
                "edges": [],
                "shards": [],
            }
        ),
        encoding="utf-8",
    )

    result = run_serve_session([], cwd=root)

    assert result.returncode == 1
    assert result.stdout == ""
    assert "Traceback" not in result.stderr
    lines = [line for line in result.stderr.splitlines() if line.strip()]
    assert len(lines) == 1, result.stderr
    assert "malformed symbol record" in lines[0]


def test_malformed_shard_records_warn_and_are_ignored(tmp_path):
    root = built_python_repo(tmp_path)
    graph_path = root / ".atlas" / "graph.json"
    payload = json.loads(graph_path.read_text(encoding="utf-8"))
    shard = root / ".atlas" / "shards" / "signatures-9999.json"
    shard.parent.mkdir(parents=True)
    shard.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "key": "signatures-9999",
                "section": "signatures",
                "file": None,
                "records": [
                    {
                        "id": "symbol:app.py#bad",
                        "name": "bad",
                        "qualified_name": "bad",
                        "path": "app.py",
                        "line": "not-an-integer",
                        "signature": "def bad()",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    payload["shards"] = [
        {
            "key": "signatures-9999",
            "path": ".atlas/shards/signatures-9999.json",
            "section": "signatures",
            "file": None,
            "records": 1,
        }
    ]
    graph_path.write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8"
    )

    result = run_serve_session(
        [tool_call(1, "search_signatures", {"query": "bad"})], cwd=root
    )

    assert result.returncode == 0, result.stderr
    warnings = [
        line for line in result.stderr.splitlines() if line.strip()
    ]
    assert len(warnings) == 1, result.stderr
    assert "ignored 1 malformed signature records" in warnings[0]
    assert structured(messages(result)[0])["count"] == 0


def _setup_outside_shard(
    root: Path, shard_target: Path, shard_index_path: str
) -> None:
    graph_path = root / ".atlas" / "graph.json"
    payload = json.loads(graph_path.read_text(encoding="utf-8"))
    record = dict(payload["symbols"][0])
    record.update(
        {
            "id": "symbol:outside.py#evil",
            "name": "evil",
            "qualified_name": "evil",
            "path": "outside.py",
        }
    )
    shard_target.parent.mkdir(parents=True, exist_ok=True)
    shard_target.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "key": "signatures-9999",
                "section": "signatures",
                "file": None,
                "records": [record],
            }
        ),
        encoding="utf-8",
    )
    payload["shards"] = [
        {
            "key": "signatures-9999",
            "path": shard_index_path,
            "section": "signatures",
            "file": None,
            "records": 1,
        }
    ]
    graph_path.write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8"
    )


def _assert_outside_shard_rejected(root: Path, shard_index_path: str) -> None:
    result = run_serve_session(
        [
            tool_call(
                1, "resolve_symbol", {"query": "symbol:outside.py#evil"}
            ),
            tool_call(2, "resolve_symbol", {"query": "run"}),
        ],
        cwd=root,
    )

    assert result.returncode == 0, result.stderr
    warnings = [line for line in result.stderr.splitlines() if line.strip()]
    assert warnings == [
        f"atlas serve: warning: ignored shard outside the layout: {shard_index_path}"
    ]
    responses = messages(result)
    assert structured(responses[0])["found"] is False
    assert structured(responses[1])["found"] is True


def test_shard_paths_outside_the_locked_layout_warn_and_are_ignored(tmp_path):
    root = built_python_repo(tmp_path)
    _setup_outside_shard(root, root / "outside.json", "outside.json")
    _assert_outside_shard_rejected(root, "outside.json")


def test_symlinked_shard_outside_the_layout_warns_and_is_ignored(tmp_path):
    root = built_python_repo(tmp_path)
    outside = tmp_path / "outside.json"
    _setup_outside_shard(
        root, outside, ".atlas/shards/signatures-9999.json"
    )
    shard = root / ".atlas" / "shards" / "signatures-9999.json"
    shard.parent.mkdir(parents=True, exist_ok=True)
    try:
        shard.symlink_to(outside)
    except OSError:
        pytest.skip("symlinks require elevated privileges on this platform")

    _assert_outside_shard_rejected(root, ".atlas/shards/signatures-9999.json")


def test_linked_shard_subdirectory_outside_the_layout_warns_and_is_ignored(
    tmp_path,
):
    root = built_python_repo(tmp_path)
    outside_dir = tmp_path / "outside_dir"
    _setup_outside_shard(
        root,
        outside_dir / "signatures-9999.json",
        ".atlas/shards/escape/signatures-9999.json",
    )
    shards_dir = root / ".atlas" / "shards"
    shards_dir.mkdir(parents=True, exist_ok=True)
    link_dir = shards_dir / "escape"
    if sys.platform == "win32":
        linked = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_dir), str(outside_dir)],
            capture_output=True,
            text=True,
        )
        if linked.returncode != 0:
            pytest.skip(
                "directory junctions require permission in this environment"
            )
    else:
        try:
            link_dir.symlink_to(outside_dir, target_is_directory=True)
        except OSError:
            pytest.skip("symlinks require elevated privileges on this platform")

    _assert_outside_shard_rejected(
        root, ".atlas/shards/escape/signatures-9999.json"
    )


def test_serve_resolves_and_traverses_conditional_python_imports(tmp_path):
    root = tmp_path / "conditional_serve_repo"
    root.mkdir()
    (root / "primary.py").write_text(
        "def fast_step() -> int:\n    return 1\n", encoding="utf-8"
    )
    (root / "fallback.py").write_text(
        "def slow_step() -> int:\n    return 2\n", encoding="utf-8"
    )
    (root / "local_helper.py").write_text(
        "def assist() -> int:\n    return 3\n", encoding="utf-8"
    )
    (root / "app.py").write_text(
        "try:\n"
        "    from primary import fast_step\n"
        "except ImportError:\n"
        "    from fallback import slow_step\n\n"
        "try:\n"
        "    import local_helper as helper\n"
        "except ImportError:\n"
        "    import missing_helper as helper\n\n\n"
        "def run_primary() -> None:\n"
        "    fast_step()\n"
        "    helper.assist()\n\n\n"
        "def run_fallback() -> None:\n"
        "    slow_step()\n",
        encoding="utf-8",
    )

    build = run_atlas("build", cwd=root)
    assert build.returncode == 0, build.stderr

    result = run_serve_session(
        [
            tool_call(1, "resolve_symbol", {"query": "slow_step"}),
            tool_call(2, "get_callees", {"symbol": "run_primary", "depth": 1}),
            tool_call(3, "get_callees", {"symbol": "run_fallback", "depth": 1}),
        ],
        cwd=root,
    )

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    resolved, primary_callees, fallback_callees = (
        structured(item) for item in messages(result)
    )
    assert resolved["found"] is True
    assert resolved["symbol"]["id"] == "symbol:fallback.py#slow_step"
    assert {node["id"] for node in primary_callees["nodes"]} == {
        "symbol:app.py#run_primary",
        "symbol:primary.py#fast_step",
        "symbol:local_helper.py#assist",
    }
    assert {node["id"] for node in fallback_callees["nodes"]} == {
        "symbol:app.py#run_fallback",
        "symbol:fallback.py#slow_step",
    }


def test_missing_or_bad_shards_warn_but_graph_still_serves(tmp_path):
    root = built_python_repo(tmp_path)
    graph_path = root / ".atlas" / "graph.json"
    payload = json.loads(graph_path.read_text(encoding="utf-8"))
    bad_shard = root / ".atlas" / "shards" / "signatures-9999.json"
    bad_shard.parent.mkdir(parents=True)
    bad_shard.write_text("{not json", encoding="utf-8")
    payload["shards"] = [
        {
            "key": "signatures-9998",
            "path": ".atlas/shards/signatures-9998.json",
            "section": "signatures",
            "file": None,
            "records": 1,
        },
        {
            "key": "signatures-9999",
            "path": ".atlas/shards/signatures-9999.json",
            "section": "signatures",
            "file": None,
            "records": 1,
        },
    ]
    graph_path.write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8"
    )

    result = run_serve_session(
        [tool_call(1, "resolve_symbol", {"query": "helper"})], cwd=root
    )

    assert result.returncode == 0, result.stderr
    warnings = [
        line for line in result.stderr.splitlines() if line.strip()
    ]
    assert len(warnings) == 2, result.stderr
    assert warnings[0].startswith("atlas serve: warning: shard missing:")
    assert warnings[1].startswith("atlas serve: warning: shard invalid:")
    assert structured(messages(result)[0])["found"] is True


def test_non_ascii_signatures_round_trip_as_utf8(tmp_path):
    root = tmp_path / "unicode_repo"
    root.mkdir()
    (root / "greet.py").write_text(
        'def greet(name: str = "café") -> str:\n'
        "    return name\n",
        encoding="utf-8",
    )
    build = run_atlas("build", cwd=root)
    assert build.returncode == 0, build.stderr

    result = run_serve_session(
        [
            tool_call(1, "resolve_symbol", {"query": "greet"}),
            tool_call(2, "search_signatures", {"query": "café"}),
        ],
        cwd=root,
    )

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    resolved, found = (structured(item) for item in messages(result))
    assert resolved["symbol"]["signature"] == (
        'def greet(name: str = "café") -> str'
    )
    assert found["count"] == 1
    assert found["matches"][0]["id"] == "symbol:greet.py#greet"


def test_capped_graph_answers_every_entry_and_signature_from_shards(tmp_path):
    root = tmp_path / "many_entries_repo"
    root.mkdir()
    for index in range(1, 1001):
        (root / f"mod_{index:04d}.py").write_text(
            "import typer\n"
            "app = typer.Typer()\n\n"
            "@app.command()\n"
            f"def cmd_{index:04d}() -> None:\n"
            "    pass\n",
            encoding="utf-8",
        )

    build = run_atlas("build", cwd=root)
    assert build.returncode == 0, build.stderr
    assert "capped with" in build.stdout

    payload = graph(root)
    shard_sections = {shard["section"] for shard in payload["shards"]}
    assert {"entries", "signatures"} <= shard_sections
    assert all((root / shard["path"]).is_file() for shard in payload["shards"])

    shard_entries: list[dict] = []
    shard_symbols: list[dict] = []
    for shard in payload["shards"]:
        shard_payload = json.loads(
            (root / shard["path"]).read_text(encoding="utf-8")
        )
        if shard["section"] == "entries":
            shard_entries.extend(shard_payload["records"])
        elif shard["section"] == "signatures":
            shard_symbols.extend(shard_payload["records"])

    shard_entry_ids = {entry["id"] for entry in shard_entries}
    shard_symbol_ids = {symbol["id"] for symbol in shard_symbols}
    assert shard_entry_ids
    assert shard_symbol_ids

    # Remove every record that the shards carry, so Serve can only answer by
    # reading the shard files rather than graph.json alone.
    payload["entries"] = [
        entry for entry in payload["entries"] if entry["id"] not in shard_entry_ids
    ]
    payload["symbols"] = [
        symbol
        for symbol in payload["symbols"]
        if symbol["id"] not in shard_symbol_ids
    ]
    (root / ".atlas" / "graph.json").write_text(
        json.dumps(payload), encoding="utf-8"
    )
    expected_entries = payload["entries"] + shard_entries
    expected_symbols = payload["symbols"] + shard_symbols

    result = run_serve_session(
        [
            tool_call(1, "list_entries"),
            tool_call(
                2, "search_signatures", {"query": "def cmd_", "mode": "prefix"}
            ),
            tool_call(
                3,
                "resolve_symbol",
                {"query": "symbol:mod_1000.py#cmd_1000"},
            ),
        ],
        cwd=root,
    )

    assert result.returncode == 0, result.stderr
    responses = messages(result)
    assert len(responses) == 3

    entries = structured(responses[0])
    flattened = [
        item
        for kind in ("cli", "route", "export")
        for item in entries["groups"][kind]
    ]
    assert entries["count"] == len(expected_entries) == 1000
    assert len(flattened) == 1000
    assert {item["id"] for item in flattened} == {
        entry["id"] for entry in expected_entries
    }
    last = next(
        item
        for item in flattened
        if item["id"] == "entry:cli:cmd_1000"
    )
    assert last["target"] == "symbol:mod_1000.py#cmd_1000"
    assert last["target_symbol"] == next(
        symbol
        for symbol in expected_symbols
        if symbol["id"] == "symbol:mod_1000.py#cmd_1000"
    )

    signatures = structured(responses[1])
    assert signatures["count"] == 1000
    assert {symbol["id"] for symbol in signatures["matches"]} == {
        symbol["id"] for symbol in expected_symbols
    }

    resolved = structured(responses[2])
    assert resolved["found"] is True
    assert resolved["match"] == "id"
    assert resolved["symbol"]["id"] == "symbol:mod_1000.py#cmd_1000"


def test_serve_help_documents_the_optional_path():
    result = run_atlas("serve", "--help")

    assert result.returncode == 0
    assert result.stderr == ""
    assert "path" in result.stdout
    assert "Serve MCP" in result.stdout


def test_missing_graph_fails_with_one_clean_line(tmp_path):
    root = tmp_path / "empty"
    root.mkdir()

    result = run_serve_session([], cwd=root)

    assert result.returncode == 1
    assert result.stdout == ""
    assert "Traceback" not in result.stderr
    lines = [line for line in result.stderr.splitlines() if line.strip()]
    assert len(lines) == 1, result.stderr
    assert lines[0].startswith("atlas serve: ")


def test_missing_or_non_directory_root_fails_cleanly(tmp_path):
    absent = tmp_path / "absent"
    missing = run_serve_session([], tmp_path, str(absent))
    assert missing.returncode == 1
    assert missing.stdout == ""
    lines = [line for line in missing.stderr.splitlines() if line.strip()]
    assert len(lines) == 1
    assert "root not found" in lines[0]

    file_root = tmp_path / "plain.txt"
    file_root.write_text("not a directory\n", encoding="utf-8")
    not_a_directory = run_serve_session([], tmp_path, str(file_root))
    assert not_a_directory.returncode == 1
    assert not_a_directory.stdout == ""
    lines = [
        line
        for line in not_a_directory.stderr.splitlines()
        if line.strip()
    ]
    assert len(lines) == 1
    assert "not a directory" in lines[0]


def test_empty_repository_answers_with_empty_results(tmp_path):
    root = tmp_path / "empty_repo"
    root.mkdir()
    assert run_atlas("build", cwd=root).returncode == 0

    result = run_serve_session(
        [
            tool_call(1, "list_entries"),
            tool_call(2, "search_signatures", {"query": "def"}),
            tool_call(3, "resolve_symbol", {"query": "anything"}),
        ],
        cwd=root,
    )

    assert result.returncode == 0, result.stderr
    responses = messages(result)
    assert structured(responses[0]) == {
        "count": 0,
        "groups": {"cli": [], "route": [], "export": []},
    }
    assert structured(responses[1])["count"] == 0
    assert structured(responses[2])["reason"] == "not_found"


def test_initialize_reports_protocol_version_and_shared_version(tmp_path):
    root = built_python_repo(tmp_path)

    result = run_serve_session(
        [
            request(
                1,
                "initialize",
                {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1.0"},
                },
            ),
            notification("notifications/initialized"),
            request(2, "ping"),
        ],
        cwd=root,
    )

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert messages(result) == [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "atlas", "version": EXPECTED_VERSION},
            },
        },
        {"jsonrpc": "2.0", "id": 2, "result": {}},
    ]


def test_initialize_echoes_supported_versions_and_falls_back_to_latest(tmp_path):
    root = built_python_repo(tmp_path)
    requests = [
        request(1, "initialize", {"protocolVersion": "2024-11-05"}),
        request(2, "initialize", {"protocolVersion": "2025-03-26"}),
        request(3, "initialize", {"protocolVersion": "1999-01-01"}),
    ]

    result = run_serve_session(requests, cwd=root)

    assert result.returncode == 0, result.stderr
    versions = [
        message["result"]["protocolVersion"] for message in messages(result)
    ]
    assert versions == ["2024-11-05", "2025-03-26", "2025-06-18"]


def test_tools_list_exposes_exactly_the_five_read_only_tools(tmp_path):
    root = built_python_repo(tmp_path)

    result = run_serve_session([request(1, "tools/list")], cwd=root)

    assert result.returncode == 0, result.stderr
    payload = messages(result)
    assert len(payload) == 1
    tools = payload[0]["result"]["tools"]
    assert [tool["name"] for tool in tools] == TOOL_NAMES
    for tool in tools:
        assert tool["description"]
        assert tool["inputSchema"]["type"] == "object"
        assert tool["annotations"] == READ_ONLY_ANNOTATIONS
        assert set(tool) >= {
            "name",
            "description",
            "inputSchema",
            "annotations",
        }

    schemas = {tool["name"]: tool["inputSchema"] for tool in tools}
    assert schemas["resolve_symbol"]["required"] == ["query"]
    assert schemas["resolve_symbol"]["properties"]["query"]["type"] == "string"
    for name in ("get_callers", "get_callees"):
        depth = schemas[name]["properties"]["depth"]
        assert depth["type"] == "integer"
        assert depth["minimum"] == 1
        assert depth["maximum"] == 3
        assert schemas[name]["required"] == ["symbol"]
    assert schemas["list_entries"]["properties"] == {}
    assert schemas["search_signatures"]["required"] == ["query"]
    assert schemas["search_signatures"]["properties"]["mode"]["enum"] == [
        "substring",
        "prefix",
    ]


def test_committed_golden_session_matches_exactly(tmp_path):
    root = built_python_repo(tmp_path)
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert golden["fixture"] == "python_repo"
    assert golden["protocol_version"] == "2025-06-18"

    requests = [exchange["request"] for exchange in golden["exchanges"]]
    expected = [
        exchange["response"]
        for exchange in golden["exchanges"]
        if exchange["response"] is not None
    ]

    result = run_serve_session(requests, cwd=root)

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    responses = messages(result)
    assert responses == expected

    notifications = [
        exchange
        for exchange in golden["exchanges"]
        if isinstance(exchange["request"], dict)
        and "id" not in exchange["request"]
    ]
    assert len(notifications) == 2
    assert len(responses) == len(golden["exchanges"]) - len(notifications)

    assert responses[0]["result"]["serverInfo"]["version"] == EXPECTED_VERSION
    assert [
        tool["name"] for tool in responses[2]["result"]["tools"]
    ] == TOOL_NAMES
    for response in responses:
        if "result" in response and "structuredContent" in response["result"]:
            result_payload = response["result"]
            assert result_payload["isError"] is False
            assert (
                json.loads(result_payload["content"][0]["text"])
                == result_payload["structuredContent"]
            )


def test_protocol_errors_are_json_rpc_errors_without_crashing(tmp_path):
    root = built_python_repo(tmp_path)

    result = run_serve_session(
        [
            '{"jsonrpc": "2.0", "id": 1',
            request(2, "resources/list"),
            tool_call(3, "read_file", {"path": "app.py"}),
            request(4, "tools/call", {"arguments": {}}),
            notification("notifications/cancelled", {"requestId": 2}),
            request(5, "ping"),
        ],
        cwd=root,
    )

    assert result.returncode == 0, result.stderr
    payload = messages(result)
    assert [message["id"] for message in payload] == [None, 2, 3, 4, 5]
    assert payload[0]["error"]["code"] == -32700
    assert payload[1]["error"]["code"] == -32601
    assert payload[2]["error"]["code"] == -32602
    assert payload[3]["error"]["code"] == -32602
    assert payload[4] == {"jsonrpc": "2.0", "id": 5, "result": {}}
