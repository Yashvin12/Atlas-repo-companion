"""Black-box acceptance tests for `atlas build`.

Every test copies a committed fixture (or generates one) into `tmp_path`,
runs the CLI as a subprocess, and inspects only output files, exit codes, and
stdio. Atlas internals are never imported here.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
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
    payload = {key: value for key, value in graph.items() if key != "graph_hash"}
    expected = hashlib.sha256(
        json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()
    assert graph["graph_hash"] == f"sha256:{expected}"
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
    assert "__future__" not in imports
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


def test_python_click_and_argparse_entries(tmp_path):
    root = copy_fixture(tmp_path, "python_entries_repo")

    result = run_atlas("build", cwd=root)

    assert result.returncode == 0, result.stderr
    graph = _graph(root)
    entries = {
        (entry["kind"], entry["name"], entry["target"])
        for entry in graph["entries"]
    }
    assert entries == {
        ("cli", "group", "symbol:app.py#group"),
        ("cli", "hello", "symbol:app.py#hello"),
        ("cli", "serve", "symbol:app.py#serve_cmd"),
        ("route", "GET /items", "symbol:app.py#items"),
        ("route", "POST /items", "symbol:app.py#items"),
        ("route", "ROUTE /ping", "symbol:app.py#ping"),
    }
    assert {
        symbol["qualified_name"] for symbol in graph["symbols"]
    } == {"hello", "group", "serve_cmd", "items", "ping"}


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

    topology = _section(text, "## Topology")
    assert ".atlas" not in topology
    assert "CODEMAP.md" not in topology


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


def test_typescript_fixture_uses_right_grammars_and_records(tmp_path):
    root = copy_fixture(tmp_path, "typescript_repo")

    result = run_atlas("build", str(root))

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    graph = _graph(root)

    files = {record["path"]: record for record in graph["files"]}
    assert sorted(files) == [
        "src/component.tsx",
        "src/index.ts",
        "src/util.ts",
        "src/widget.jsx",
    ]
    assert files["src/component.tsx"]["language"] == "typescript"
    assert files["src/widget.jsx"]["language"] == "javascript"
    assert files["src/index.ts"]["imports"] == [
        {
            "module": "./util",
            "names": ["Box", "distance"],
            "line": 1,
            "resolved": "file:src/util.ts",
        }
    ]

    signatures = {
        symbol["qualified_name"]: symbol["signature"]
        for symbol in graph["symbols"]
    }
    assert signatures == {
        "distance": "export function distance(a: Point, b: Point): number",
        "Box": "export class Box",
        "Box.constructor": "constructor(public width: number)",
        "Box.label": "label = (prefix: string): string =>",
        "Box.area": "area(): number",
        "FancyBox": "export class FancyBox extends Box implements Point",
        "scale": "export const scale = (value: number, factor: number): number =>",
        "load": "export const load = async (value: number): Promise<number> =>",
        "single": "export const single = value =>",
        "measure": "export function measure(size: number): number",
        "hidden": "function hidden(value: number): number",
        "main": "export default function main(): number",
        "Badge": "export function Badge(props: { label: string })",
        "Widget": "export function Widget()",
    }
    exported = {
        symbol["qualified_name"]: symbol["exported"]
        for symbol in graph["symbols"]
    }
    assert exported["hidden"] is True
    assert exported["main"] is True
    assert exported["Box.area"] is False
    assert {
        (entry["kind"], entry["name"], entry["target"])
        for entry in graph["entries"]
    } == {
        ("cli", "build", "symbol:src/index.ts#main"),
        ("cli", "lint", "file:src/index.ts"),
        ("export", "Point", None),
        ("export", "distance", "symbol:src/util.ts#distance"),
        ("export", "Box", "symbol:src/util.ts#Box"),
        ("export", "FancyBox", "symbol:src/util.ts#FancyBox"),
        ("export", "default", "symbol:src/index.ts#main"),
        ("export", "measure", "symbol:src/index.ts#measure"),
        ("export", "resize", "symbol:src/index.ts#scale"),
        ("export", "hidden", "symbol:src/index.ts#hidden"),
        ("export", "scale", "symbol:src/index.ts#scale"),
        ("export", "load", "symbol:src/index.ts#load"),
        ("export", "single", "symbol:src/index.ts#single"),
        ("export", "Badge", "symbol:src/component.tsx#Badge"),
        ("export", "Widget", "symbol:src/widget.jsx#Widget"),
    }
    assert _calls(graph) == {
        ("measure", "Box"),
        ("measure", "distance"),
        ("measure", "scale"),
        ("main", "measure"),
    }
    assert {
        (
            record["path"],
            _qualified(graph)[record["caller"]],
            _qualified(graph)[record["callee"]],
            tuple(record["arguments"]),
        )
        for record in graph["data_flow"]
    } == {
        ("src/index.ts", "measure", "scale", ("size", "2")),
        ("src/index.ts", "main", "measure", ("4",)),
    }

    text = _codemap(root)
    assert "export const scale = (value: number, factor: number): number =>" in text
    assert "export class Box" in text
    assert "### CLI" in text
    assert "`build`" in text
    assert "`lint`" in text


def test_typescript_double_build_is_byte_identical(tmp_path):
    root = copy_fixture(tmp_path, "typescript_repo")

    first = run_atlas("build", str(root))
    assert first.returncode == 0
    before = {
        path: path.read_bytes()
        for path in [root / GRAPH, root / CODEMAP]
    }

    second = run_atlas("build", str(root))
    assert second.returncode == 0
    after = {
        path: path.read_bytes()
        for path in [root / GRAPH, root / CODEMAP]
    }

    assert before == after
    for payload in after.values():
        assert b"\r" not in payload
        assert str(root) not in payload.decode("utf-8")


def test_typescript_js_specifier_and_module_extensions(tmp_path):
    root = copy_fixture(tmp_path, "ts_modules_repo")

    result = run_atlas("build", cwd=root)

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    graph = _graph(root)

    files = {record["path"]: record for record in graph["files"]}
    assert {
        path: record["language"] for path, record in files.items()
    } == {
        "src/extra.cts": "typescript",
        "src/extra.mts": "typescript",
        "src/legacy.cjs": "javascript",
        "src/legacy.mjs": "javascript",
        "src/main.ts": "typescript",
        "src/util.ts": "typescript",
    }
    assert not any(record["opaque"] for record in files.values())
    assert files["src/main.ts"]["imports"] == [
        {
            "module": "./util.js",
            "names": ["ping"],
            "line": 1,
            "resolved": "file:src/util.ts",
        }
    ]
    assert _calls(graph) == {("run", "ping")}
    assert {
        symbol["qualified_name"]: symbol["signature"]
        for symbol in graph["symbols"]
    } == {
        "ping": "export function ping(value: number): number",
        "run": "export function run(): number",
        "mts": "export function mts(value: number): number",
        "cts": "export function cts(value: number): number",
        "esm": "export function esm(): number",
        "commonjs": "export function commonjs(): number",
    }


def test_polyglot_opaque_files_and_no_cross_language_calls(tmp_path):
    root = copy_fixture(tmp_path, "polyglot_repo")

    result = run_atlas("build", str(root))

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    graph = _graph(root)

    opaque_paths = {
        "src/go/main.go": "go",
        "src/rust/lib.rs": "rust",
        "src/java/App.java": "java",
        "src/c/main.c": "c",
        "src/ruby/app.rb": "ruby",
    }
    files = {record["path"]: record for record in graph["files"]}
    for path, language in opaque_paths.items():
        record = files[path]
        assert record["opaque"] is True
        assert record["language"] == language
        assert record["symbols"] == []
        assert record["imports"]
    assert files["src/python/app.py"]["opaque"] is False
    assert files["src/ts/app.ts"]["opaque"] is False

    assert all(
        symbol["path"] not in opaque_paths for symbol in graph["symbols"]
    )
    assert {
        record["module"] for record in files["src/go/main.go"]["imports"]
    } == {"fmt", "os"}
    assert {
        record["module"] for record in files["src/rust/lib.rs"]["imports"]
    } == {"std::collections::HashMap", "helpers"}
    assert {
        record["module"] for record in files["src/java/App.java"]["imports"]
    } == {"java.util.List", "java.util.Collections.emptyList"}
    assert {
        record["module"] for record in files["src/c/main.c"]["imports"]
    } == {"stdio.h", "local.h"}
    assert {
        record["module"] for record in files["src/ruby/app.rb"]["imports"]
    } == {"json", "helper"}

    symbols = {symbol["id"]: symbol for symbol in graph["symbols"]}
    language = {record["path"]: record["language"] for record in graph["files"]}
    call_edges = [
        edge for edge in graph["edges"] if edge["kind"] == "calls"
    ]
    for edge in call_edges:
        caller = symbols[edge["from"]]
        callee = symbols[edge["to"]]
        assert language[caller["path"]] == language[callee["path"]]
        assert caller["path"] not in opaque_paths
        assert callee["path"] not in opaque_paths

    assert _calls(graph) == {("py_only", "shared"), ("ts_helper", "shared")}
    shared_targets = {
        (symbols[edge["from"]]["path"], symbols[edge["to"]]["path"])
        for edge in call_edges
        if symbols[edge["to"]]["name"] == "shared"
    }
    assert shared_targets == {
        ("src/python/app.py", "src/python/app.py"),
        ("src/ts/app.ts", "src/ts/app.ts"),
    }

    opaque = _section(_codemap(root), "## Opaque files")
    for path in opaque_paths:
        assert f"`{path}`" in opaque


def test_unknown_non_mvp_languages_are_opaque_with_imports(tmp_path):
    root = tmp_path / "unknown_opaque"
    root.mkdir()
    (root / "app.py").write_text(
        "def handle(value: int) -> int:\n    return value\n", encoding="utf-8"
    )
    (root / "app.php").write_text(
        "<?php\n"
        "use Symfony\\Component\\HttpFoundation\\Request;\n"
        "require_once 'bootstrap.php';\n"
        "function handle($value) { return $value; }\n",
        encoding="utf-8",
    )
    (root / "Main.kt").write_text(
        "import kotlinx.coroutines.*\n"
        'fun main() { println("hi") }\n',
        encoding="utf-8",
    )

    result = run_atlas("build", cwd=root)

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    graph = _graph(root)
    files = {record["path"]: record for record in graph["files"]}
    php = files["app.php"]
    assert php["opaque"] is True
    assert php["language"] == "php"
    assert php["symbols"] == []
    assert {record["module"] for record in php["imports"]} == {
        "Symfony\\Component\\HttpFoundation\\Request",
        "bootstrap.php",
    }
    kotlin = files["Main.kt"]
    assert kotlin["opaque"] is True
    assert kotlin["language"] == "kotlin"
    assert kotlin["symbols"] == []
    assert {record["module"] for record in kotlin["imports"]} == {
        "kotlinx.coroutines.*"
    }
    assert files["app.py"]["opaque"] is False
    assert _calls(graph) == set()

    opaque = _section(_codemap(root), "## Opaque files")
    assert "`app.php` (php)" in opaque
    assert "`Main.kt` (kotlin)" in opaque


def test_entries_and_topology_keep_visible_detail_when_spilled(tmp_path):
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

    result = run_atlas("build", cwd=root)

    assert result.returncode == 0, result.stderr
    assert "capped with" in result.stdout
    text = _codemap(root)
    assert len(text.splitlines()) <= 2000
    assert len(text.encode("utf-8")) <= 60 * 1024

    entries = _section(text, "## Entries")
    assert "Graph Shard `entries`" in entries
    assert "`cmd_0001`" in entries
    assert "`cmd_1000`" not in entries
    topology = _section(text, "## Topology")
    assert "Graph Shard `topology-modules`" in topology
    assert "module summaries" in topology

    graph = _graph(root)
    assert len(graph["entries"]) == 1000
    shard = next(
        record for record in graph["shards"] if record["section"] == "entries"
    )
    payload = json.loads((root / shard["path"]).read_text(encoding="utf-8"))
    rendered = set(re.findall(r"`(cmd_\d{4})`", entries))
    shard_names = {record["name"] for record in payload["records"]}
    all_names = {record["name"] for record in graph["entries"]}
    assert rendered | shard_names == all_names
    assert "cmd_1000" in shard_names


def test_large_fixture_caps_codemap_and_preserves_every_symbol(tmp_path):
    root = tmp_path / "large_repo"
    root.mkdir()
    lines = ["import typer", "", "app = typer.Typer()", ""]
    for index in range(1, 2201):
        lines.extend(
            [
                f"def f{index:04d}(value: int) -> int:",
                "    return value + 1",
                "",
            ]
        )
    lines.extend(["@app.command()", "def run() -> None:"])
    lines.extend(f"    f{index:04d}({index})" for index in range(1, 2201))
    (root / "large.py").write_text("\n".join(lines) + "\n", encoding="utf-8")

    result = run_atlas("build", str(root))

    assert result.returncode == 0, result.stderr
    assert "capped with" in result.stdout
    text = _codemap(root)
    assert len(text.splitlines()) <= 2000
    assert len(text.encode("utf-8")) <= 60 * 1024
    assert "Graph Shard" in text
    assert "## Topology" in text
    assert "## Entries" in text
    assert "## Signatures" in text
    assert str(root) not in text

    graph = _graph(root)
    assert len(graph["symbols"]) == 2201
    sections = {shard["section"] for shard in graph["shards"]}
    assert {"data-flow", "call-chains", "signatures"} <= sections

    shard_symbols: set[str] = set()
    for shard in graph["shards"]:
        shard_path = root / shard["path"]
        assert shard_path.is_file()
        assert shard["key"] in text
        payload = json.loads(shard_path.read_text(encoding="utf-8"))
        assert payload["key"] == shard["key"]
        assert payload["section"] == shard["section"]
        assert len(payload["records"]) == shard["records"]
        if payload["section"] == "signatures":
            shard_symbols.update(record["id"] for record in payload["records"])

    all_symbols = {symbol["id"] for symbol in graph["symbols"]}
    rendered = {symbol_id for symbol_id in all_symbols if symbol_id in text}
    assert rendered | shard_symbols == all_symbols
    assert "symbol:large.py#f2200" in shard_symbols
    assert "symbol:large.py#f2200" not in text

    outputs = [
        root / GRAPH,
        root / CODEMAP,
        *sorted((root / ".atlas" / "shards").glob("*.json")),
    ]
    before = {path.relative_to(root): path.read_bytes() for path in outputs}
    second = run_atlas("build", str(root))
    assert second.returncode == 0
    assert second.stdout == result.stdout
    after = {path.relative_to(root): path.read_bytes() for path in outputs}
    assert before == after


def test_unparseable_supported_file_degrades_to_opaque_with_warning(tmp_path):
    root = copy_fixture(tmp_path, "unparseable_repo")
    (root / "blob.bin").write_bytes(b"\x00\x01\x02binary")

    result = run_atlas("build", cwd=root)

    assert result.returncode == 0
    assert "Traceback" not in result.stderr
    warnings = [
        line for line in result.stderr.splitlines() if line.strip()
    ]
    assert len(warnings) == 1
    assert warnings[0].startswith("atlas build: warning: broken.py: ")
    assert "line 1" in warnings[0]
    assert "expected" in warnings[0]

    graph = _graph(root)
    files = {record["path"]: record for record in graph["files"]}
    assert "blob.bin" not in files
    assert files["broken.py"]["opaque"] is True
    assert files["broken.py"]["unparseable"] is True
    assert files["broken.py"]["reason"] == "parse_error"
    assert files["broken.py"]["symbols"] == []
    assert files["good.py"]["opaque"] is False
    assert [symbol["qualified_name"] for symbol in graph["symbols"]] == ["good"]
    assert graph["symbols"][0]["signature"] == "def good() -> int"

    text = _codemap(root)
    assert "blob.bin (binary)" in _section(text, "## Topology")
    opaque = _section(text, "## Opaque files")
    assert "`broken.py` (python, unparseable)" in opaque


def test_crlf_and_bom_source_is_normalized(tmp_path):
    root = tmp_path / "newline_repo"
    root.mkdir()
    (root / "weird.py").write_bytes(
        b"\xef\xbb\xbfdef weird(value: int) -> int:\r\n"
        b"    return value\r\n"
    )

    result = run_atlas("build", cwd=root)

    assert result.returncode == 0, result.stderr
    graph = _graph(root)
    assert [symbol["signature"] for symbol in graph["symbols"]] == [
        "def weird(value: int) -> int"
    ]
    for path in [root / GRAPH, root / CODEMAP]:
        payload = path.read_bytes()
        assert b"\r" not in payload
        assert not payload.startswith(b"\xef\xbb\xbf")


def test_git_repo_uses_head_sha_for_source_sha(tmp_path):
    root = copy_fixture(tmp_path, "python_repo")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(
        ["git", "config", "user.email", "atlas@example.com"],
        cwd=root,
        check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Atlas Test"],
        cwd=root,
        check=True,
    )
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(
        ["git", "commit", "-qm", "fixture"], cwd=root, check=True
    )
    expected = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout.strip()

    result = run_atlas("build", cwd=root)

    assert result.returncode == 0, result.stderr
    assert _graph(root)["source_sha"] == expected


def test_empty_repository_still_renders_every_section(tmp_path):
    root = tmp_path / "empty_repo"
    root.mkdir()

    result = run_atlas("build", cwd=root)

    assert result.returncode == 0, result.stderr
    graph = _graph(root)
    assert graph["files"] == []
    assert graph["symbols"] == []
    assert graph["entries"] == []
    text = _codemap(root)
    positions = [text.index(heading) for heading in HEADINGS]
    assert positions == sorted(positions)


def test_conditional_python_imports_in_except_and_elif_are_recorded(tmp_path):
    root = tmp_path / "conditional_imports_repo"
    root.mkdir()
    (root / "primary.py").write_text(
        "def fast_fn() -> int:\n    return 1\n", encoding="utf-8"
    )
    (root / "fallback.py").write_text(
        "def slow_fn() -> int:\n    return 2\n", encoding="utf-8"
    )
    (root / "opt_a.py").write_text(
        "def feature_a() -> int:\n    return 3\n", encoding="utf-8"
    )
    (root / "opt_b.py").write_text(
        "def feature_b() -> int:\n    return 4\n", encoding="utf-8"
    )
    (root / "app.py").write_text(
        "import sys\n\n"
        "try:\n"
        "    from primary import fast_fn\n"
        "except ImportError:\n"
        "    from fallback import slow_fn\n\n"
        'if sys.platform == "win32":\n'
        "    from opt_a import feature_a\n"
        'elif sys.platform == "linux":\n'
        "    from opt_b import feature_b\n\n\n"
        "def main() -> None:\n"
        "    fast_fn()\n"
        "    slow_fn()\n"
        "    feature_a()\n"
        "    feature_b()\n",
        encoding="utf-8",
    )

    result = run_atlas("build", cwd=root)

    assert result.returncode == 0, result.stderr
    graph = _graph(root)
    files = {record["path"]: record for record in graph["files"]}
    imports = {record["module"]: record for record in files["app.py"]["imports"]}
    assert set(imports) == {"sys", "primary", "fallback", "opt_a", "opt_b"}
    assert imports["fallback"]["resolved"] == "file:fallback.py"
    assert imports["fallback"]["names"] == ["slow_fn"]
    assert imports["opt_b"]["resolved"] == "file:opt_b.py"
    assert imports["opt_b"]["names"] == ["feature_b"]
    assert _calls(graph) == {
        ("main", "fast_fn"),
        ("main", "slow_fn"),
        ("main", "feature_a"),
        ("main", "feature_b"),
    }


def test_conditional_same_name_python_fallback_bindings(tmp_path):
    root = tmp_path / "conditional_same_name_repo"
    root.mkdir()
    (root / "local_mod.py").write_text(
        "def run_local() -> int:\n    return 1\n", encoding="utf-8"
    )
    (root / "local_first.py").write_text(
        "def run_first() -> int:\n    return 2\n", encoding="utf-8"
    )
    (root / "local_a.py").write_text(
        "def shared_fn() -> int:\n    return 3\n\n"
        "def clash() -> int:\n    return 4\n",
        encoding="utf-8",
    )
    (root / "local_b.py").write_text(
        "def shared_fn() -> int:\n    return 5\n\n"
        "def clash() -> int:\n    return 6\n",
        encoding="utf-8",
    )
    (root / "app.py").write_text(
        "try:\n"
        "    import local_mod as helper\n"
        "except ImportError:\n"
        "    import missing_mod as helper\n\n"
        "try:\n"
        "    from missing_first import run_first as first_fn\n"
        "except ImportError:\n"
        "    from local_first import run_first as first_fn\n\n"
        "try:\n"
        "    import local_a as shared_mod\n"
        "except ImportError:\n"
        "    import local_b as shared_mod\n\n"
        "try:\n"
        "    from local_a import clash as clash_fn\n"
        "except ImportError:\n"
        "    from local_b import clash as clash_fn\n\n\n"
        "def caller_ok() -> None:\n"
        "    helper.run_local()\n"
        "    first_fn()\n\n\n"
        "def caller_ambiguous() -> None:\n"
        "    shared_mod.shared_fn()\n"
        "    clash_fn()\n",
        encoding="utf-8",
    )

    result = run_atlas("build", cwd=root)

    assert result.returncode == 0, result.stderr
    graph = _graph(root)
    assert _calls(graph) == {
        ("caller_ok", "run_local"),
        ("caller_ok", "run_first"),
    }

