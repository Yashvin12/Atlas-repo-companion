"""Black-box acceptance tests for `atlas build`.

Every test copies a committed fixture (or generates one) into `tmp_path`,
runs the CLI as a subprocess, and inspects only output files, exit codes, and
stdio. Atlas internals are never imported here.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from tests.support import copy_fixture, run_atlas

CODEMAP = "CODEMAP.md"
GRAPH = Path(".atlas") / "graph.json"
TIMESTAMP = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}")
HEADINGS = (
    "## Topology",
    "## Entries",
    "## Call chains",
    "## Signatures",
    "## Data flow (intra-file)",
    "## Opaque files",
)


def _graph(root: Path) -> dict:
    return json.loads((root / GRAPH).read_text(encoding="utf-8"))


def _codemap(root: Path) -> str:
    return (root / CODEMAP).read_text(encoding="utf-8")


def _symbols(graph: dict) -> dict[str, dict]:
    return {symbol["id"]: symbol for symbol in graph["symbols"]}


def _qualified(graph: dict) -> dict[str, str]:
    return {symbol["id"]: symbol["qualified_name"] for symbol in graph["symbols"]}


def _calls(graph: dict) -> set[tuple[str, str]]:
    names = _qualified(graph)
    return {
        (names[edge["from"]], names[edge["to"]])
        for edge in graph["edges"]
        if edge["kind"] == "calls"
    }


def _section(text: str, heading: str) -> str:
    start = text.index(heading)
    rest = text[start + len(heading) :]
    match = re.search(r"^## ", rest, re.MULTILINE)
    return rest[: match.start()] if match else rest


def test_build_defaults_to_cwd_and_writes_locked_layout(tmp_path):
    root = copy_fixture(tmp_path, "python_repo")

    result = run_atlas("build", cwd=root)

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert result.stdout == (
        "atlas build: 2 files, 12 symbols, 4 entries; "
        "CODEMAP.md within cap\n"
    )
    assert (root / GRAPH).is_file()
    assert (root / CODEMAP).is_file()

    graph = _graph(root)
    assert graph["schema_version"] == 1
    assert graph["atlas_version"] == "0.1.0"
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", graph["source_sha"])
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", graph["graph_hash"])
    assert graph["shards"] == []


def test_python_fixture_records_files_symbols_entries_imports_and_calls(tmp_path):
    root = copy_fixture(tmp_path, "python_repo")
    assert run_atlas("build", cwd=root).returncode == 0
    graph = _graph(root)

    files = {record["path"]: record for record in graph["files"]}
    assert sorted(files) == ["app.py", "util.py"]
    assert {record["language"] for record in files.values()} == {"python"}
    assert not any(record["opaque"] for record in files.values())

    app = files["app.py"]
    assert app["id"] == "file:app.py"
    assert set(app["symbols"]) == {
        "symbol:app.py#add",
        "symbol:app.py#health",
        "symbol:app.py#level1",
        "symbol:app.py#level2",
        "symbol:app.py#level3",
        "symbol:app.py#level4",
        "symbol:app.py#main",
        "symbol:app.py#run",
    }
    imports = {record["module"]: record for record in app["imports"]}
    assert imports["util"]["resolved"] == "file:util.py"
    assert imports["util"]["names"] == ["Counter", "helper"]
    assert imports["fastapi"]["resolved"] is None
    assert imports["typer"]["resolved"] is None

    symbols = {symbol["qualified_name"]: symbol for symbol in graph["symbols"]}
    assert symbols["add"]["kind"] == "function"
    assert symbols["add"]["signature"] == "def add(a: int, b: int) -> int"
    assert symbols["add"]["line"] == 16
    assert symbols["add"]["end_line"] == 17
    assert symbols["add"]["exported"] is True
    assert symbols["helper"]["signature"] == "def helper(value: int) -> int"
    assert symbols["Counter"]["kind"] == "class"
    assert symbols["Counter"]["signature"] == "class Counter"
    assert symbols["Counter.__init__"]["kind"] == "method"
    assert (
        symbols["Counter.__init__"]["signature"]
        == "def __init__(self, start: int = 0) -> None"
    )
    assert (
        symbols["Counter.increment"]["signature"]
        == "async def increment(self, by: int = 1) -> int"
    )
    assert symbols["health"]["decorators"] == ['@app.get("/health")']
    assert symbols["run"]["decorators"] == ["@cli.command()"]
    assert symbols["run"]["exported"] is True
    assert symbols["main"]["exported"] is False

    entries = {
        (entry["kind"], entry["name"], entry["target"]) for entry in graph["entries"]
    }
    assert entries == {
        ("cli", "run", "symbol:app.py#run"),
        ("route", "GET /health", "symbol:app.py#health"),
        ("export", "add", "symbol:app.py#add"),
        ("export", "run", "symbol:app.py#run"),
    }

    assert _calls(graph) == {
        ("add", "helper"),
        ("level3", "level4"),
        ("level2", "level3"),
        ("level1", "level2"),
        ("run", "add"),
        ("run", "Counter"),
        ("run", "level1"),
        ("main", "run"),
    }

    flow = {
        (
            record["path"],
            _qualified(graph)[record["caller"]],
            _qualified(graph)[record["callee"]],
        )
        for record in graph["data_flow"]
    }
    assert flow == {
        ("app.py", "run", "add"),
        ("app.py", "run", "level1"),
        ("app.py", "level1", "level2"),
        ("app.py", "level2", "level3"),
        ("app.py", "level3", "level4"),
        ("app.py", "main", "run"),
    }
    assert all(
        _symbols(graph)[record["caller"]]["path"]
        == _symbols(graph)[record["callee"]]["path"]
        == record["path"]
        for record in graph["data_flow"]
    )
    add_call = next(
        record
        for record in graph["data_flow"]
        if _qualified(graph)[record["caller"]] == "run"
        and _qualified(graph)[record["callee"]] == "add"
    )
    assert add_call["arguments"] == ["count", "2"]


def test_python_codemap_has_fixed_sections_chains_and_data_flow(tmp_path):
    root = copy_fixture(tmp_path, "python_repo")
    assert run_atlas("build", cwd=root).returncode == 0
    text = _codemap(root)

    positions = [text.index(heading) for heading in HEADINGS]
    assert positions == sorted(positions)
    assert "### CLI" in text
    assert "### Routes" in text
    assert "### Exports" in text
    assert "def add(a: int, b: int) -> int" in text
    assert "async def increment(self, by: int = 1) -> int" in text
    assert "`symbol:app.py#run`" in text

    chains = _section(text, "## Call chains")
    assert "truncated" in chains
    assert "level4" not in chains

    flow = _section(text, "## Data flow (intra-file)")
    assert "app.py" in flow
    assert "util.py" not in flow

    opaque = _section(text, "## Opaque files")
    assert "No Opaque Files" in opaque


def test_python_double_build_is_byte_identical_and_hygienic(tmp_path):
    root = copy_fixture(tmp_path, "python_repo")

    first = run_atlas("build", cwd=root)
    assert first.returncode == 0
    outputs = [root / GRAPH, root / CODEMAP]
    before = {path: path.read_bytes() for path in outputs}

    second = run_atlas("build", cwd=root)
    assert second.returncode == 0
    after = {path: path.read_bytes() for path in outputs}

    assert before == after
    assert first.stdout == second.stdout
    for payload in after.values():
        assert b"\r" not in payload
        text = payload.decode("utf-8")
        assert str(root) not in text
        assert TIMESTAMP.search(text) is None
        assert "generated_at" not in text
        assert payload.endswith(b"\n")


def test_missing_root_and_non_directory_root_fail_cleanly(tmp_path):
    missing = tmp_path / "absent"
    missing_result = run_atlas("build", str(missing))
    assert missing_result.returncode == 1
    assert missing_result.stdout == ""
    assert "Traceback" not in missing_result.stderr
    lines = [line for line in missing_result.stderr.splitlines() if line.strip()]
    assert len(lines) == 1
    assert lines[0].startswith("atlas build: ")

    file_root = tmp_path / "plain.txt"
    file_root.write_text("not a directory\n", encoding="utf-8")
    file_result = run_atlas("build", str(file_root))
    assert file_result.returncode == 1
    assert file_result.stdout == ""
    assert "Traceback" not in file_result.stderr
    lines = [line for line in file_result.stderr.splitlines() if line.strip()]
    assert len(lines) == 1
    assert lines[0].startswith("atlas build: ")
