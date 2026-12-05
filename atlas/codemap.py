"""CODEMAP rendering with a hard line/byte cap and deterministic Graph Shards."""

from __future__ import annotations

from atlas.graph import (
    ENTRY_KINDS,
    MAX_CALL_DEPTH,
    CapFailure,
    TopologyEntry,
)

MAX_CODEMAP_LINES = 2000
MAX_CODEMAP_BYTES = 60 * 1024
SIGNATURE_CHUNK = 100
CHAIN_RENDER_LIMIT = 5000
VISIBLE_ENTRIES_PER_KIND = 5
ENTRY_TITLES = {"cli": "CLI", "route": "Routes", "export": "Exports"}


def _within_cap(text: str) -> bool:
    return (
        len(text.splitlines()) <= MAX_CODEMAP_LINES
        and len(text.encode("utf-8")) <= MAX_CODEMAP_BYTES
    )


def _topology_tree(topology: list[TopologyEntry]):
    tree: dict = {}
    binary: set[str] = set()
    for entry in topology:
        parts = entry.path.split("/")
        node = tree
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = None
        if entry.binary:
            binary.add(entry.path)
    return tree, binary


def _tree_lines(
    node: dict, prefix: str, binary: set[str], parts: list[str]
) -> list[str]:
    lines: list[str] = []
    items = sorted(node.items(), key=lambda item: item[0].encode("utf-8"))
    for index, (name, child) in enumerate(items):
        last = index == len(items) - 1
        connector = "`-- " if last else "|-- "
        full_path = "/".join([*parts, name])
        if isinstance(child, dict):
            lines.append(f"{prefix}{connector}{name}/")
            lines.extend(
                _tree_lines(
                    child,
                    prefix + ("    " if last else "|   "),
                    binary,
                    [*parts, name],
                )
            )
        else:
            marker = " (binary)" if full_path in binary else ""
            lines.append(f"{prefix}{connector}{name}{marker}")
    return lines


def _module_rows(graph: dict) -> list[dict]:
    return [
        {
            "path": record["path"],
            "language": record["language"],
            "lines": record["lines"],
            "symbols": len(record["symbols"]),
            "opaque": record["opaque"],
        }
        for record in graph["files"]
    ]


def _topology_lines(
    graph: dict,
    topology: list[TopologyEntry],
    spill_modules: bool,
) -> list[str]:
    tree, binary = _topology_tree(topology)
    lines = [".", *_tree_lines(tree, "", binary, [])]
    lines.append("")
    if spill_modules:
        rows = _module_rows(graph)
        by_language: dict[str, int] = {}
        for row in rows:
            by_language[row["language"]] = by_language.get(row["language"], 0) + 1
        summary = ", ".join(
            f"{language} {count}"
            for language, count in sorted(by_language.items())
        )
        lines.append(
            f"- Graph Shard `topology-modules`: {len(rows)} module summaries "
            f"({summary})."
        )
        return lines
    lines.extend(
        [
            "| Path | Language | Lines | Symbols | Opaque |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for row in _module_rows(graph):
        opaque = "yes" if row["opaque"] else "no"
        lines.append(
            f"| `{row['path']}` | {row['language']} | {row['lines']} | "
            f"{row['symbols']} | {opaque} |"
        )
    return lines


def _entry_line(entry: dict) -> str:
    target = f"`{entry['target']}`" if entry["target"] else "(unresolved)"
    return (
        f"- `{entry['name']}` -> {target} "
        f"(`{entry['path']}:{entry['line']}`)"
    )


def _visible_entries(entries: list[dict]) -> list[dict]:
    visible: list[dict] = []
    for kind in ENTRY_KINDS:
        visible.extend(
            [entry for entry in entries if entry["kind"] == kind][
                :VISIBLE_ENTRIES_PER_KIND
            ]
        )
    return visible


def _entries_lines(graph: dict, spill_entries: bool) -> list[str]:
    entries = graph["entries"]
    visible = _visible_entries(entries) if spill_entries else entries
    lines: list[str] = []
    for kind in ENTRY_KINDS:
        lines.append(f"### {ENTRY_TITLES[kind]}")
        matching = [entry for entry in visible if entry["kind"] == kind]
        if not matching:
            lines.append("_None._")
        else:
            lines.extend(_entry_line(entry) for entry in matching)
        lines.append("")
    if spill_entries:
        visible_ids = {entry["id"] for entry in visible}
        hidden = [entry for entry in entries if entry["id"] not in visible_ids]
        if hidden:
            counts = {kind: 0 for kind in ENTRY_KINDS}
            for entry in hidden:
                counts[entry["kind"]] = counts.get(entry["kind"], 0) + 1
            lines.append(
                f"- Graph Shard `entries`: {len(hidden)} further entries "
                f"(cli: {counts['cli']}, routes: {counts['route']}, "
                f"exports: {counts['export']})."
            )
    return lines


def _build_chains(graph: dict) -> list[dict]:
    symbols = {symbol["id"]: symbol for symbol in graph["symbols"]}
    entries = {entry["id"]: entry for entry in graph["entries"]}
    adjacency: dict[str, list[str]] = {}
    for edge in graph["edges"]:
        if edge["kind"] == "calls":
            adjacency.setdefault(edge["from"], []).append(edge["to"])
    for node_id in adjacency:
        adjacency[node_id].sort(
            key=lambda symbol_id: (
                symbols[symbol_id]["path"],
                symbols[symbol_id]["line"],
                symbol_id,
            )
        )

    chains: list[dict] = []
    budget = CHAIN_RENDER_LIMIT
    seen_roots: set[str] = set()
    for entry in graph["entries"]:
        target = entry["target"]
        if not target or target not in symbols or target in seen_roots:
            continue
        seen_roots.add(target)
        nodes: list[dict] = []

        def walk(symbol_id: str, depth: int, path: frozenset[str]) -> None:
            nonlocal budget
            if budget <= 0:
                nodes.append(
                    {
                        "symbol": None,
                        "depth": depth,
                        "truncated": True,
                        "cycle": False,
                        "limit": True,
                    }
                )
                return
            if symbol_id in path:
                nodes.append(
                    {
                        "symbol": symbol_id,
                        "depth": depth,
                        "truncated": False,
                        "cycle": True,
                    }
                )
                budget -= 1
                return
            nodes.append(
                {
                    "symbol": symbol_id,
                    "depth": depth,
                    "truncated": False,
                    "cycle": False,
                }
            )
            budget -= 1
            further = adjacency.get(symbol_id, [])
            if depth >= MAX_CALL_DEPTH:
                if further:
                    nodes.append(
                        {
                            "symbol": None,
                            "depth": depth + 1,
                            "truncated": True,
                            "cycle": False,
                        }
                    )
                return
            for callee in further:
                walk(callee, depth + 1, path | {symbol_id})

        walk(target, 0, frozenset())
        chains.append(
            {
                "entry": entry["id"],
                "root": target,
                "name": entries[entry["id"]]["name"],
                "nodes": nodes,
            }
        )
    return chains


def _call_chain_lines(graph: dict, chains: list[dict], spill: bool) -> list[str]:
    if spill:
        return [
            f"- Graph Shard `call-chains`: {len(chains)} entry-rooted call chains."
        ]
    if not chains:
        return ["No call chains from Entries."]
    symbols = {symbol["id"]: symbol for symbol in graph["symbols"]}
    lines: list[str] = []
    for chain in chains:
        root = symbols[chain["root"]]
        lines.append(
            f"- `{chain['name']}` (`{root['id']}`, line {root['line']})"
        )
        for node in chain["nodes"][1:]:
            indent = "  " * node["depth"]
            if node.get("limit"):
                lines.append(f"{indent}- ... (truncated: chain limit)")
            elif node["cycle"]:
                lines.append(f"{indent}- ... (cycle)")
            elif node["truncated"]:
                lines.append(f"{indent}- ... (truncated: depth 3)")
            else:
                symbol = symbols[node["symbol"]]
                lines.append(
                    f"{indent}- `{symbol['qualified_name']}` "
                    f"(`{symbol['id']}`, line {symbol['line']})"
                )
    return lines


def _signature_chunks(graph: dict) -> list[list[dict]]:
    symbols = sorted(
        graph["symbols"],
        key=lambda symbol: (
            symbol["path"],
            symbol["line"],
            symbol["qualified_name"],
            symbol["id"],
        ),
    )
    return [
        symbols[index : index + SIGNATURE_CHUNK]
        for index in range(0, len(symbols), SIGNATURE_CHUNK)
    ]


def _signature_lines(
    graph: dict, chunks: list[list[dict]], spilled: set[int]
) -> list[str]:
    if not chunks:
        return ["No symbols parsed."]
    lines: list[str] = []
    last_path: str | None = None
    for index, chunk in enumerate(chunks):
        if index in spilled:
            first, last = chunk[0], chunk[-1]
            lines.append(
                f"- Graph Shard `signatures-{index + 1:04d}`: "
                f"{len(chunk)} signatures "
                f"({first['path']}:{first['line']}-{last['path']}:{last['line']})"
            )
            last_path = None
            continue
        for symbol in chunk:
            if symbol["path"] != last_path:
                if last_path is not None:
                    lines.append("")
                lines.append(f"### `{symbol['path']}`")
                last_path = symbol["path"]
            lines.append(
                f"- `{symbol['id']}` — `{symbol['signature']}` "
                f"(line {symbol['line']})"
            )
    return lines


def _data_flow_lines(graph: dict, spill: bool) -> list[str]:
    records = graph["data_flow"]
    if spill:
        return [
            f"- Graph Shard `data-flow`: {len(records)} intra-file call records."
        ]
    if not records:
        return ["No intra-file data flow recorded."]
    lines: list[str] = []
    for record in records:
        arguments = (
            ", ".join(f"`{argument}`" for argument in record["arguments"])
            if record["arguments"]
            else "none"
        )
        lines.append(
            f"- `{record['path']}:{record['line']}`: "
            f"`{record['caller']}` -> `{record['callee']}` "
            f"(args: {arguments})"
        )
    return lines


def _opaque_lines(graph: dict, spill: bool) -> list[str]:
    files = [record for record in graph["files"] if record["opaque"]]
    if spill:
        return [f"- Graph Shard `opaque-files`: {len(files)} Opaque Files."]
    if not files:
        return ["No Opaque Files."]
    lines: list[str] = []
    for record in files:
        marker = ", unparseable" if record.get("unparseable") else ""
        lines.append(
            f"### `{record['path']}` ({record['language']}{marker})"
        )
        imports = (
            ", ".join(f"`{item['module']}`" for item in record["imports"])
            if record["imports"]
            else "(none)"
        )
        lines.append(f"- imports: {imports}")
    return lines


def _render(
    graph: dict,
    topology: list[TopologyEntry],
    spilled_sections: set[str],
    spilled_chunks: set[int],
    chunks: list[list[dict]],
    chains: list[dict],
) -> str:
    lines = [
        "# CODEMAP",
        "",
        f"- Source SHA: `{graph['source_sha']}`",
        f"- Graph hash: `{graph['graph_hash']}`",
        f"- Atlas version: `{graph['atlas_version']}`",
        "- Coverage: Python and TypeScript/JavaScript symbols and calls; "
        "other code is recorded as Opaque Files.",
        "",
        "## Topology",
        "",
        *_topology_lines(graph, topology, "topology" in spilled_sections),
        "",
        "## Entries",
        "",
        *_entries_lines(graph, "entries" in spilled_sections),
        "## Call chains",
        "",
        *_call_chain_lines(graph, chains, "call-chains" in spilled_sections),
        "",
        "## Signatures",
        "",
        *_signature_lines(graph, chunks, spilled_chunks),
        "",
        "## Data flow (intra-file)",
        "",
        *_data_flow_lines(graph, "data-flow" in spilled_sections),
        "",
        "## Opaque files",
        "",
        *_opaque_lines(graph, "opaque-files" in spilled_sections),
        "",
    ]
    return "\n".join(lines)


def _shards(
    graph: dict,
    spilled_sections: set[str],
    spilled_chunks: set[int],
    chunks: list[list[dict]],
    chains: list[dict],
) -> list[dict]:
    shards: list[dict] = []

    def add(key: str, section: str, records: list[dict]) -> None:
        shards.append(
            {
                "key": key,
                "section": section,
                "file": None,
                "records": records,
            }
        )

    if "opaque-files" in spilled_sections:
        add(
            "opaque-files",
            "opaque-files",
            [record for record in graph["files"] if record["opaque"]],
        )
    if "data-flow" in spilled_sections:
        add("data-flow", "data-flow", graph["data_flow"])
    if "call-chains" in spilled_sections:
        add("call-chains", "call-chains", chains)
    for index in sorted(spilled_chunks):
        add(
            f"signatures-{index + 1:04d}",
            "signatures",
            chunks[index],
        )
    if "topology" in spilled_sections:
        add("topology-modules", "topology", _module_rows(graph))
    if "entries" in spilled_sections:
        visible_ids = {entry["id"] for entry in _visible_entries(graph["entries"])}
        hidden = [
            entry for entry in graph["entries"] if entry["id"] not in visible_ids
        ]
        if hidden:
            add("entries", "entries", hidden)
    return sorted(shards, key=lambda shard: shard["key"])


def render_codemap(
    graph: dict, topology: list[TopologyEntry]
) -> tuple[str, list[dict]]:
    """Render CODEMAP, spilling whole sections then signature chunks."""

    chunks = _signature_chunks(graph)
    chains = _build_chains(graph)
    spilled_sections: set[str] = set()
    spilled_chunks: set[int] = set()
    opaque_files = [record for record in graph["files"] if record["opaque"]]
    module_rows = _module_rows(graph)

    while True:
        text = _render(
            graph,
            topology,
            spilled_sections,
            spilled_chunks,
            chunks,
            chains,
        )
        if _within_cap(text):
            break
        if opaque_files and "opaque-files" not in spilled_sections:
            spilled_sections.add("opaque-files")
            continue
        if graph["data_flow"] and "data-flow" not in spilled_sections:
            spilled_sections.add("data-flow")
            continue
        if chains and "call-chains" not in spilled_sections:
            spilled_sections.add("call-chains")
            continue
        if len(chunks) > 1 and len(spilled_chunks) < len(chunks) - 1:
            candidate = max(
                index for index in range(len(chunks)) if index not in spilled_chunks
            )
            spilled_chunks.add(candidate)
            continue
        if module_rows and "topology" not in spilled_sections:
            spilled_sections.add("topology")
            continue
        if "entries" not in spilled_sections:
            if len(_visible_entries(graph["entries"])) < len(graph["entries"]):
                spilled_sections.add("entries")
                continue
        raise CapFailure("CODEMAP cannot fit within the cap")

    shards = _shards(
        graph, spilled_sections, spilled_chunks, chunks, chains
    )
    return text, shards
