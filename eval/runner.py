"""Dual-mode Eval Suite runner and CLI (`python -m eval.runner`)."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from eval.freeze import DEFAULT_EVAL_DIR, verify_freeze
from eval.models import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_GROQ_MODEL,
    ModelClient,
    create_model_client,
)
from eval.scoring import extract_answer_json, score_task_response, summarize_scoreboard
from eval.tools import AtlasWorkspaceTools, GrepWorkspaceTools, build_atlas_env


class EvalGovernanceError(RuntimeError):
    """Raised when freeze, model-pin, or repository-SHA governance checks fail."""


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _format_prompts(task: dict[str, Any], mode_cfg: dict[str, Any]) -> tuple[str, str]:
    system_prompt = str(mode_cfg["system_prompt"])
    user_prompt = str(mode_cfg["user_prompt_template"]).format(
        task_id=task["id"],
        repo=task["repo"],
        repo_sha=task["repo_sha"],
        category=task["category"],
        start_entry_json=json.dumps(task["start_entry"], separators=(",", ":"), ensure_ascii=False),
        question=task["question"],
    )
    return system_prompt, user_prompt


_LIVE_IGNORED_DIRS: tuple[str, ...] = (
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "dist",
    "build",
    ".next",
    "coverage",
    "target",
    "vendor",
    ".agents",
    "atlas-bundle",
)


def _open_workspace_tools(
    mode: str,
    repo_dir: Path,
    tools: Any | None,
    *,
    live_scoped: bool = False,
    scope: str | None = None,
) -> Any:
    if tools is not None:
        return nullcontext(tools)
    if mode == "atlas":
        return AtlasWorkspaceTools(
            repo_dir,
            scope=scope if live_scoped else None,
            compact_schemas=live_scoped,
            include_file_siblings=live_scoped,
        )
    if mode == "grep_only":
        if live_scoped:
            return GrepWorkspaceTools(
                repo_dir,
                extra_ignored_dirs=_LIVE_IGNORED_DIRS,
                max_file_bytes=512 * 1024,
            )
        return GrepWorkspaceTools(repo_dir)
    raise ValueError(f"Unsupported eval mode: {mode!r}")


def _slim_symbol(sym: Any) -> Any:
    if not isinstance(sym, dict):
        return sym
    slim: dict[str, Any] = {}
    for key in ("id", "line", "end_line", "signature", "depth"):
        if key in sym and sym[key] is not None:
            if key == "end_line" and sym.get("end_line") == sym.get("line"):
                continue
            slim[key] = sym[key]
    return slim


def _slim_grep_match(match: Any) -> Any:
    if not isinstance(match, dict):
        return match
    out: dict[str, Any] = {}
    if "path" in match:
        out["path"] = match["path"]
    if "line" in match:
        out["line"] = match["line"]
    if "text" in match:
        text = str(match["text"])
        out["text"] = text[:200] + ("..." if len(text) > 200 else "")
    return out


def _trim_content_to_budget(compacted: dict[str, Any], max_chars: int) -> None:
    content = compacted.get("content")
    if not isinstance(content, str):
        return
    lines = content.splitlines()
    start_line = compacted.get("start_line")
    if len(lines) > 1:
        lo, hi = 1, len(lines)
        best = 0
        while lo <= hi:
            mid = (lo + hi) // 2
            compacted["content"] = "\n".join(lines[:mid]) + "\n... [truncated]"
            compacted["truncated"] = True
            if isinstance(start_line, int):
                compacted["end_line"] = start_line + mid - 1
            if len(json.dumps(compacted, ensure_ascii=False)) <= max_chars:
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        if best > 0:
            compacted["content"] = "\n".join(lines[:best]) + "\n... [truncated]"
            compacted["truncated"] = True
            if isinstance(start_line, int):
                compacted["end_line"] = start_line + best - 1
            return

    # Single oversized line fallback
    compacted["content"] = ""
    compacted["truncated"] = True
    overhead = len(json.dumps(compacted, ensure_ascii=False))
    suffix = "\n... [truncated]"
    budget = max(0, max_chars - overhead - len(suffix) - 16)
    compacted["content"] = content[:budget] + suffix


def _json_len(value: Any) -> int:
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False))


def _collapse_edges(raw_edges: list[Any], kept_ids: set[str], *, limit: int = 60) -> tuple[list[str], bool]:
    grouped: dict[tuple[str, str], list[int]] = {}
    order: list[tuple[str, str]] = []
    skipped = False
    for edge in raw_edges:
        if not isinstance(edge, dict):
            continue
        src = str(edge.get("from", ""))
        dst = str(edge.get("to", ""))
        if kept_ids and (src not in kept_ids or dst not in kept_ids):
            skipped = True
            continue
        line = edge.get("line", 0)
        key = (src, dst)
        if key not in grouped:
            if len(order) >= limit:
                skipped = True
                continue
            grouped[key] = []
            order.append(key)
        if isinstance(line, int) and line not in grouped[key]:
            grouped[key].append(line)
    collapsed = [
        f"{src} -> {dst} :{','.join(str(ln) for ln in grouped[(src, dst)])}"
        for src, dst in order
    ]
    return collapsed, skipped


def _compact_tool_result(
    result: dict[str, Any],
    *,
    tool_name: str = "",
    arguments: dict[str, Any] | None = None,
    max_chars: int = 3500,
) -> dict[str, Any]:
    """Strip redundant fields and cap oversized payloads for live runs."""

    if not isinstance(result, dict):
        return result

    compacted = dict(result)
    if "symbol" in compacted and isinstance(compacted["symbol"], dict):
        compacted["symbol"] = _slim_symbol(compacted["symbol"])
    if isinstance(compacted.get("file_symbols"), list):
        compacted["file_symbols"] = [_slim_symbol(s) for s in compacted["file_symbols"][:25]]
        if len(result["file_symbols"]) > 25:
            compacted["truncated"] = True
    if isinstance(compacted.get("candidates"), list):
        compacted["candidates"] = [_slim_symbol(c) for c in compacted["candidates"][:20]]
        if len(result["candidates"]) > 20:
            compacted["truncated"] = True
    if isinstance(compacted.get("other_in_file"), list):
        compacted["other_in_file"] = [_slim_symbol(s) for s in compacted["other_in_file"][:20]]
    if isinstance(compacted.get("nodes"), list):
        compacted["nodes"] = [_slim_symbol(n) for n in compacted["nodes"][:25]]
        if compacted["nodes"] and compacted.get("found"):
            compacted.pop("symbol", None)
            compacted.pop("query", None)
            compacted.pop("found", None)
        if len(result["nodes"]) > 25:
            compacted["truncated"] = True
    if isinstance(compacted.get("edges"), list) and tool_name in ("get_callers", "get_callees"):
        kept_ids = {
            n.get("id") for n in compacted.get("nodes", []) if isinstance(n, dict) and n.get("id")
        }
        compact_edges, skipped = _collapse_edges(result["edges"], kept_ids, limit=60)
        compacted["edges"] = compact_edges
        if skipped:
            compacted["truncated"] = True
    if compacted.get("found") and tool_name == "resolve_symbol":
        compacted.pop("query", None)
        compacted.pop("found", None)
        compacted.pop("match", None)
    if isinstance(compacted.get("matches"), list):
        raw_matches = result["matches"]
        is_grep = tool_name == "grep_search" or (
            raw_matches and isinstance(raw_matches[0], dict) and "text" in raw_matches[0] and "signature" not in raw_matches[0]
        )
        if is_grep:
            compacted["matches"] = [_slim_grep_match(m) for m in raw_matches[:25]]
            if len(raw_matches) > 25:
                compacted["truncated"] = True
        else:
            compacted["matches"] = [_slim_symbol(m) for m in raw_matches[:25]]
            if len(raw_matches) > 25:
                compacted["truncated"] = True
            if compacted.get("count", 0) > 0:
                compacted.pop("mode", None)
                compacted.pop("query", None)
    if isinstance(compacted.get("groups"), dict):
        non_empty_groups = [v for v in result["groups"].values() if isinstance(v, list) and v]
        total_entries = sum(len(v) for v in non_empty_groups)
        if len(non_empty_groups) <= 1:
            per_kind_limit = 40
        else:
            per_kind_limit = 12 if total_entries > 24 else 15
        slim_groups: dict[str, list[dict[str, Any]]] = {}
        kept_entries = 0
        for kind, items in compacted["groups"].items():
            if not isinstance(items, list) or not items:
                continue
            slim_items: list[dict[str, Any]] = []
            for item in items[:per_kind_limit]:
                if not isinstance(item, dict):
                    continue
                target = item.get("target")
                path = item.get("path")
                entry_obj: dict[str, Any] = {}
                if "name" in item:
                    entry_obj["name"] = item["name"]
                if target is not None:
                    entry_obj["target"] = target
                if "path" in item and not (
                    isinstance(target, str)
                    and isinstance(path, str)
                    and target.startswith(f"symbol:{path}#")
                ):
                    entry_obj["path"] = path
                if "line" in item:
                    entry_obj["line"] = item["line"]
                slim_items.append(entry_obj)
            kept_entries += len(slim_items)
            if slim_items:
                slim_groups[kind] = slim_items
        compacted["groups"] = slim_groups
        if total_entries > kept_entries:
            compacted["truncated"] = True

    if tool_name == "search_signatures" and compacted.get("count") == 0:
        q = str((arguments or {}).get("query", ""))
        if "/" in q or q.endswith((".py", ".ts", ".tsx", ".js", ".jsx")):
            compacted["hint"] = (
                "search_signatures matches signature text (e.g. 'def ' or function name), "
                "not file paths. Use read_file with line ranges or resolve_symbol instead."
            )

    if _json_len(compacted) <= max_chars:
        return compacted

    if isinstance(compacted.get("content"), str):
        _trim_content_to_budget(compacted, max_chars)
    elif isinstance(compacted.get("files"), list):
        while len(compacted["files"]) > 1 and _json_len(compacted) > max_chars:
            compacted["files"].pop()
            compacted["truncated"] = True
    elif isinstance(compacted.get("matches"), list):
        if isinstance(compacted.get("other_in_file"), list):
            while compacted["other_in_file"] and _json_len(compacted) > max_chars:
                compacted["other_in_file"].pop()
            if not compacted["other_in_file"]:
                compacted.pop("other_in_file", None)
        while len(compacted["matches"]) > 1 and _json_len(compacted) > max_chars:
            compacted["matches"].pop()
            compacted["truncated"] = True
    elif isinstance(compacted.get("groups"), dict):
        while _json_len(compacted) > max_chars:
            largest_kind = max(
                (k for k, v in compacted["groups"].items() if isinstance(v, list) and len(v) > 1),
                key=lambda k: len(compacted["groups"][k]),
                default=None,
            )
            if largest_kind is None:
                break
            compacted["groups"][largest_kind].pop()
            compacted["truncated"] = True
    elif isinstance(compacted.get("file_symbols"), list):
        while len(compacted["file_symbols"]) > 1 and _json_len(compacted) > max_chars:
            compacted["file_symbols"].pop()
            compacted["truncated"] = True
    elif isinstance(compacted.get("candidates"), list):
        while len(compacted["candidates"]) > 1 and _json_len(compacted) > max_chars:
            compacted["candidates"].pop()
            compacted["truncated"] = True
    elif isinstance(compacted.get("nodes"), list):
        for min_depth in (2, 1):
            if _json_len(compacted) <= max_chars:
                break
            for node in compacted["nodes"]:
                if isinstance(node, dict) and node.get("depth", 0) >= min_depth:
                    node.pop("signature", None)
        while len(compacted["nodes"]) > 1 and _json_len(compacted) > max_chars:
            compacted["nodes"].pop()
            compacted["truncated"] = True
            if isinstance(compacted.get("edges"), list):
                kept_ids = {n.get("id") for n in compacted["nodes"] if isinstance(n, dict) and n.get("id")}
                compacted["edges"] = [
                    e
                    for e in compacted["edges"]
                    if (isinstance(e, str) and e.split(" -> ", 1)[0] in kept_ids and e.split(" -> ", 1)[1].rsplit(" :", 1)[0] in kept_ids)
                    or (isinstance(e, dict) and e.get("from") in kept_ids and e.get("to") in kept_ids)
                ]
    if isinstance(compacted.get("edges"), list) and len(compacted["edges"]) > 30 and _json_len(compacted) > max_chars:
        compacted["edges"] = compacted["edges"][:30]
        compacted["truncated"] = True

    if _json_len(compacted) <= max_chars:
        return compacted
    recheck = json.dumps(compacted, separators=(",", ":"), ensure_ascii=False)
    envelope = {"truncated": True, "preview": ""}
    budget = max(0, max_chars - _json_len(envelope) - 16)
    out = {"truncated": True, "preview": recheck[:budget]}
    while len(json.dumps(out, ensure_ascii=False)) > max_chars and out["preview"]:
        out["preview"] = out["preview"][:-max(1, len(out["preview"]) // 8)]
    return out


def _fmt_sym_line(sym: dict[str, Any], *, prefix_depth: bool = False) -> str:
    sid = str(sym.get("id", ""))
    line = sym.get("line")
    end_line = sym.get("end_line")
    if isinstance(line, int) and isinstance(end_line, int) and end_line > line:
        loc = f"L{line}-{end_line}"
    elif isinstance(line, int):
        loc = f"L{line}"
    else:
        loc = ""
    sig = str(sym.get("signature", ""))
    depth_tag = f"[d{sym['depth']}] " if prefix_depth and "depth" in sym else ""
    parts = [p for p in (f"{depth_tag}{sid}", loc) if p]
    head = " ".join(parts)
    return f"{head} | {sig}" if sig else head


def _short_symbol_labels(nodes: list[dict[str, Any]]) -> dict[str, str]:
    short_names: dict[str, str] = {}
    counts: dict[str, int] = {}
    for n in nodes:
        sid = str(n.get("id", ""))
        qname = sid.split("#", 1)[1] if "#" in sid else sid
        counts[qname] = counts.get(qname, 0) + 1
    for n in nodes:
        sid = str(n.get("id", ""))
        qname = sid.split("#", 1)[1] if "#" in sid else sid
        if counts.get(qname, 0) > 1 and sid.startswith("symbol:"):
            short_names[sid] = sid[len("symbol:") :]
        else:
            short_names[sid] = qname
    return short_names


def _trim_lines_to_budget(lines: list[str], max_chars: int) -> str:
    text = "\n".join(lines)
    if len(text) <= max_chars:
        return text
    kept: list[str] = []
    suffix = "\n... [truncated]"
    used = 0
    for line in lines:
        add = len(line) + (1 if kept else 0)
        if used + add + len(suffix) > max_chars:
            break
        kept.append(line)
        used += add
    if not kept:
        return text[: max(0, max_chars - len(suffix))] + suffix
    return "\n".join(kept) + suffix


def _format_atlas_tool_for_llm(
    compacted: dict[str, Any],
    *,
    tool_name: str,
    max_chars: int,
) -> str:
    """Render compacted Atlas tool output as ultra-dense plain text for LLM consumption."""

    if not isinstance(compacted, dict):
        return json.dumps(compacted, separators=(",", ":"), ensure_ascii=False)
    if "cached_from_step" in compacted or "error" in compacted or "preview" in compacted:
        return json.dumps(compacted, separators=(",", ":"), ensure_ascii=False)

    if tool_name == "search_signatures":
        matches = compacted.get("matches")
        if not isinstance(matches, list) or not matches:
            return json.dumps(compacted, separators=(",", ":"), ensure_ascii=False)
        path = compacted.get("path")
        count = compacted.get("count", len(matches))
        trunc = " truncated" if compacted.get("truncated") else ""
        header = f"path: {path} ({count}{trunc})" if path else f"matches: {count}{trunc}"
        lines = [header, *(_fmt_sym_line(m) for m in matches if isinstance(m, dict))]
        other = compacted.get("other_in_file")
        if isinstance(other, list) and other:
            lines.append("other_in_file:")
            lines.extend(_fmt_sym_line(s) for s in other if isinstance(s, dict))
        return _trim_lines_to_budget(lines, max_chars)

    if tool_name == "resolve_symbol":
        sym = compacted.get("symbol")
        if isinstance(sym, dict):
            return _fmt_sym_line(sym)
        if isinstance(compacted.get("file_symbols"), list):
            lines = [f"file_symbols: {compacted.get('path', '')}"]
            lines.extend(_fmt_sym_line(s) for s in compacted["file_symbols"] if isinstance(s, dict))
            return _trim_lines_to_budget(lines, max_chars)
        if isinstance(compacted.get("candidates"), list) and compacted["candidates"]:
            lines = [f"ambiguous: {compacted.get('query', '')}"]
            lines.extend(_fmt_sym_line(c) for c in compacted["candidates"] if isinstance(c, dict))
            return _trim_lines_to_budget(lines, max_chars)
        return json.dumps(compacted, separators=(",", ":"), ensure_ascii=False)

    if tool_name in ("get_callers", "get_callees"):
        nodes = compacted.get("nodes")
        if not isinstance(nodes, list) or not nodes:
            if isinstance(compacted.get("candidates"), list) and compacted["candidates"]:
                lines = [f"ambiguous: {compacted.get('query', '')}"]
                lines.extend(_fmt_sym_line(c) for c in compacted["candidates"] if isinstance(c, dict))
                return _trim_lines_to_budget(lines, max_chars)
            return json.dumps(compacted, separators=(",", ":"), ensure_ascii=False)
        direction = compacted.get("direction", tool_name.replace("get_", ""))
        depth = compacted.get("depth", "")
        trunc = " truncated" if compacted.get("truncated") else ""

        def _render_traversal(node_list: list[dict[str, Any]], edge_list: list[Any] | None) -> str:
            out_lines = [f"{direction} d={depth}{trunc}:", "nodes:"]
            out_lines.extend(_fmt_sym_line(n, prefix_depth=True) for n in node_list)
            if isinstance(edge_list, list) and edge_list:
                labels = _short_symbol_labels(node_list)
                out_lines.append("edges:")
                for e in edge_list:
                    if not isinstance(e, str):
                        out_lines.append(str(e))
                        continue
                    if " -> " in e and " :" in e:
                        src, rest = e.split(" -> ", 1)
                        dst, locs = rest.rsplit(" :", 1)
                        out_lines.append(f"{labels.get(src, src)} -> {labels.get(dst, dst)} :{locs}")
                    else:
                        out_lines.append(e)
            return "\n".join(out_lines)

        dict_nodes = [dict(n) for n in nodes if isinstance(n, dict)]
        edges = compacted.get("edges") if isinstance(compacted.get("edges"), list) else []
        rendered = _render_traversal(dict_nodes, edges)
        if len(rendered) <= max_chars:
            return rendered
        # Strip depth >= 2 signatures first, preserving d0/d1 signatures.
        for n in dict_nodes:
            if n.get("depth", 0) >= 2:
                n.pop("signature", None)
        rendered = _render_traversal(dict_nodes, edges)
        if len(rendered) <= max_chars:
            return rendered
        # Next strip depth >= 1 signatures if still oversized.
        for n in dict_nodes:
            if n.get("depth", 0) >= 1:
                n.pop("signature", None)
        rendered = _render_traversal(dict_nodes, edges)
        return _trim_lines_to_budget(rendered.splitlines(), max_chars)

    if tool_name == "list_entries":
        groups = compacted.get("groups")
        if not isinstance(groups, dict):
            return json.dumps(compacted, separators=(",", ":"), ensure_ascii=False)
        meta: list[str] = [str(compacted.get("count", 0))]
        if compacted.get("scoped_to"):
            meta.append(f"scope={compacted['scoped_to']}")
        if compacted.get("out_of_scope_omitted"):
            meta.append(f"+{compacted['out_of_scope_omitted']} out-of-scope")
        if compacted.get("truncated"):
            meta.append("truncated")
        lines = [f"entries ({', '.join(meta)}):"]
        for kind, items in groups.items():
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                name = item.get("name", "")
                target = item.get("target")
                line_no = item.get("line")
                loc = f"L{line_no}" if isinstance(line_no, int) else ""
                if isinstance(target, str):
                    lines.append(f"[{kind}] {name} -> {target}" + (f" ({loc})" if loc else ""))
                else:
                    path = item.get("path", "")
                    lines.append(f"[{kind}] {name} @ {path}" + (f":{loc}" if loc else ""))
        return _trim_lines_to_budget(lines, max_chars)

    if tool_name in ("read_file", "read_codemap") and isinstance(compacted.get("content"), str):
        path = compacted.get("path", tool_name)
        s_line = compacted.get("start_line", 1)
        e_line = compacted.get("end_line", s_line)
        t_line = compacted.get("total_lines", "?")
        trunc = " [truncated]" if compacted.get("truncated") else ""
        lines = [f"{path} L{s_line}-{e_line}/{t_line}{trunc}"]
        sections = compacted.get("sections")
        if isinstance(sections, dict) and sections:
            lines.append("sections: " + ", ".join(f"{k}:{v}" for k, v in sections.items()))
        lines.append(compacted["content"])
        return _trim_lines_to_budget(lines, max_chars)

    return json.dumps(compacted, separators=(",", ":"), ensure_ascii=False)


def _run_agent_loop(
    *,
    mode: str,
    repo_dir: Path,
    model_client: ModelClient,
    system_prompt: str,
    user_prompt: str,
    max_steps: int,
    temperature: float,
    max_tokens: int = 4096,
    tools: Any | None = None,
    live_scoped: bool = False,
    scope: str | None = None,
) -> dict[str, Any]:
    """Execute one bounded tool-calling loop in `mode` and return usage and raw answer."""

    messages: list[dict[str, Any]] = [{"role": "user", "content": user_prompt}]
    recorded_calls: list[dict[str, Any]] = []
    step_usage: list[dict[str, Any]] = []
    seen_calls: dict[tuple[str, str], int] = {}
    covered_sig_paths: dict[str, int] = {}
    read_ranges: dict[str, list[tuple[int, int, int]]] = {}
    steps = 0
    input_tokens = 0
    output_tokens = 0
    reasoning_tokens = 0
    cached_tokens = 0
    raw_answer = ""
    error: str | None = None
    t_start = time.perf_counter()

    with _open_workspace_tools(
        mode, repo_dir, tools, live_scoped=live_scoped, scope=scope
    ) as workspace:
        tool_defs = workspace.tool_definitions()
        for step in range(1, max_steps + 1):
            steps = step
            is_final_synthesis = bool(live_scoped and step == max_steps and step > 1 and recorded_calls)
            step_messages = (
                [
                    *messages,
                    {
                        "role": "user",
                        "content": (
                            f"Final step ({step}/{max_steps}): tools disabled. "
                            "Return ONLY the final JSON answer now."
                        ),
                    },
                ]
                if is_final_synthesis
                else messages
            )
            step_tools = [] if is_final_synthesis else tool_defs
            req_chars = len(system_prompt) + len(
                json.dumps(step_messages, separators=(",", ":"), ensure_ascii=False)
            ) + (len(json.dumps(step_tools, separators=(",", ":"), ensure_ascii=False)) if step_tools else 0)

            response = model_client.generate(
                system_prompt=system_prompt,
                messages=step_messages,
                tools=step_tools,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            in_tok = int(response.input_tokens)
            out_tok = int(response.output_tokens)
            r_tok = int(getattr(response, "reasoning_tokens", 0) or 0)
            c_tok = int(getattr(response, "cached_tokens", 0) or 0)
            input_tokens += in_tok
            output_tokens += out_tok
            reasoning_tokens += r_tok
            cached_tokens += c_tok
            step_usage.append(
                {
                    "step": step,
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                    "reasoning_tokens": r_tok,
                    "cached_tokens": c_tok,
                    "request_chars": req_chars,
                }
            )

            if not response.tool_calls:
                raw_answer = response.text
                break

            assistant_text = "" if (live_scoped and mode == "atlas") else response.text
            messages.append(
                {
                    "role": "assistant",
                    "content": assistant_text,
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "name": tc.name,
                            "arguments": tc.arguments,
                            **(
                                {"thought_signature": tc.thought_signature}
                                if tc.thought_signature
                                else {}
                            ),
                        }
                        for tc in response.tool_calls
                    ],
                }
            )
            for tc in response.tool_calls:
                args = tc.arguments or {}
                cache_key = (
                    tc.name,
                    json.dumps(args, sort_keys=True, ensure_ascii=False),
                )
                norm_path = str(args.get("path", "")).strip().replace("\\", "/").lstrip("./")
                covered_step = (
                    covered_sig_paths.get(norm_path)
                    if (live_scoped and mode == "atlas" and tc.name == "search_signatures" and norm_path)
                    else None
                )
                covered_read_step: int | None = None
                if live_scoped and mode == "atlas" and tc.name == "read_file" and norm_path:
                    req_s = args.get("start_line", 1)
                    req_e = args.get("end_line", 200)
                    if isinstance(req_s, int) and isinstance(req_e, int):
                        for s0, e0, st0 in read_ranges.get(norm_path, ()):
                            if s0 <= req_s and req_e <= e0:
                                covered_read_step = st0
                                break

                if live_scoped and cache_key in seen_calls:
                    prev_step = seen_calls[cache_key]
                    result: Any = {"cached_from_step": prev_step}
                elif covered_step is not None:
                    result = {
                        "cached_from_step": covered_step,
                        "note": f"All symbols in {norm_path} already returned at step {covered_step}.",
                    }
                elif covered_read_step is not None:
                    result = {
                        "cached_from_step": covered_read_step,
                        "note": f"Requested lines of {norm_path} already read at step {covered_read_step}.",
                    }
                else:
                    result = workspace.call_tool(tc.name, args)
                    if live_scoped and isinstance(result, dict):
                        atlas_cap = (
                            2400
                            if (mode == "atlas" and tc.name == "read_file")
                            else 3000
                            if (mode == "atlas" and tc.name == "read_codemap")
                            else 12000
                            if (mode == "atlas" and tc.name in ("get_callers", "get_callees"))
                            else 5500
                            if mode == "atlas"
                            else 3500
                        )
                        result = _compact_tool_result(
                            result, tool_name=tc.name, arguments=args, max_chars=atlas_cap
                        )
                        if (
                            mode == "atlas"
                            and tc.name == "search_signatures"
                            and norm_path
                            and not str(args.get("query", "")).strip()
                            and not result.get("truncated")
                            and result.get("count", 0) > 0
                        ):
                            covered_sig_paths[norm_path] = step
                        if (
                            mode == "atlas"
                            and tc.name == "read_file"
                            and norm_path
                            and isinstance(result.get("start_line"), int)
                            and isinstance(result.get("end_line"), int)
                            and result["end_line"] >= result["start_line"]
                        ):
                            read_ranges.setdefault(norm_path, []).append(
                                (result["start_line"], result["end_line"], step)
                            )
                    seen_calls[cache_key] = step

                if live_scoped and mode == "atlas" and isinstance(result, dict):
                    wire_cap = (
                        2000
                        if tc.name == "read_file"
                        else 2400
                        if tc.name == "read_codemap"
                        else 2600
                    )
                    serialized_tool = _format_atlas_tool_for_llm(
                        result, tool_name=tc.name, max_chars=wire_cap
                    )
                else:
                    serialized_tool = json.dumps(result, ensure_ascii=False)
                recorded_calls.append(
                    {
                        "step": step,
                        "id": tc.id,
                        "name": tc.name,
                        "arguments": tc.arguments,
                        "response_chars": len(serialized_tool),
                        "error": result.get("error") if isinstance(result, dict) else None,
                    }
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "name": tc.name,
                        "content": serialized_tool,
                    }
                )
        else:
            raw_answer = response.text if steps > 0 else ""
            error = f"Exceeded max_steps ({max_steps}) without a final answer."

    duration_ms = round((time.perf_counter() - t_start) * 1000)
    return {
        "steps": steps,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
        "reasoning_tokens": reasoning_tokens,
        "cached_tokens": cached_tokens,
        "step_usage": step_usage,
        "duration_ms": duration_ms,
        "tool_calls": recorded_calls,
        "raw_answer": raw_answer,
        "error": error,
    }


def run_task(
    task: dict[str, Any],
    *,
    mode: str,
    repo_dir: Path,
    model_client: ModelClient,
    prompts: dict[str, Any],
    rubric: dict[str, Any],
    tools: Any | None = None,
) -> dict[str, Any]:
    """Execute one Eval Suite task in `mode` (`atlas` or `grep_only`) and score it."""

    modes = prompts["modes"]
    if mode not in modes:
        raise ValueError(f"Unknown mode {mode!r}; expected one of {sorted(modes)}")

    max_steps = int(prompts["max_steps"])
    temperature = float(prompts.get("temperature", 0.0))
    system_prompt, user_prompt = _format_prompts(task, modes[mode])

    run = _run_agent_loop(
        mode=mode,
        repo_dir=repo_dir,
        model_client=model_client,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        max_steps=max_steps,
        temperature=temperature,
        tools=tools,
    )

    score = score_task_response(task, run["raw_answer"], rubric)
    if run["error"] is not None and score["passed"]:
        score = dict(score, passed=False)

    return {
        "task_id": task["id"],
        "repo": task["repo"],
        "category": task["category"],
        "mode": mode,
        "accuracy": score["accuracy"],
        "passed": score["passed"],
        "steps": run["steps"],
        "input_tokens": run["input_tokens"],
        "output_tokens": run["output_tokens"],
        "total_tokens": run["total_tokens"],
        "tool_calls": run["tool_calls"],
        "raw_answer": run["raw_answer"],
        "score": score,
        "error": run["error"],
    }


def run_live_comparison(
    repo_dir: Path | str,
    *,
    question: str,
    model_client: ModelClient,
    eval_dir: Path = DEFAULT_EVAL_DIR,
    modes: Sequence[str] = ("atlas",),
    max_steps: int | None = None,
    scope: str | None = None,
) -> dict[str, Any]:
    """Run a scoped Atlas / grep-only live run on `repo_dir` without touching frozen tasks."""

    prompts = _load_json(eval_dir / "prompts.json")
    resolved_repo = Path(repo_dir).resolve()
    effective_max_steps = int(max_steps or 6)
    temperature = float(prompts.get("temperature", 0.0))
    selected_modes = tuple(modes)
    for m in selected_modes:
        if m not in ("atlas", "grep_only"):
            raise ValueError(f"Unsupported eval mode: {m!r}")

    scope_line = f"Scope: {scope.strip()}\n" if scope and scope.strip() else ""
    mode_results: dict[str, dict[str, Any]] = {}
    for mode in selected_modes:
        if mode == "atlas":
            system_prompt = (
                f"Navigate {resolved_repo.name} using Atlas graph tools first (never `.atlas/`), "
                f"at most {effective_max_steps} steps. "
                "File known: call `search_signatures(path=...)` once without `query`. "
                "Skip `read_file` unless body logic is needed (use narrow ranges). "
                "Stop once answered and output ONLY JSON: "
                "`symbols`, `call_chain`, `signatures`, `files`, `explanation` "
                "(canonical `symbol:<path>#<Name>` IDs, POSIX paths)."
            )
            user_prompt = f"{scope_line}Question: {question.strip()}"
        else:
            system_prompt = (
                f"Navigate {resolved_repo.name} using `list_files`, `grep_search`, and `read_file`. "
                f"Never read `.atlas/` or `CODEMAP.md`. You have at most {effective_max_steps} steps. "
                "Stop searching as soon as you have the evidence and return ONLY a JSON object "
                "with keys `symbols`, `call_chain`, `signatures`, `files`, `explanation` "
                "using canonical `symbol:<path>#<Name>` IDs and repo-relative POSIX paths."
            )
            user_prompt = (
                f"Repository: {resolved_repo.name}\n"
                f"{scope_line}\n"
                f"Question:\n{question.strip()}\n\n"
                "Return ONLY JSON with keys `symbols`, `call_chain`, `signatures`, `files`, and `explanation`."
            )
        run = _run_agent_loop(
            mode=mode,
            repo_dir=resolved_repo,
            model_client=model_client,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            max_steps=effective_max_steps,
            temperature=temperature,
            max_tokens=2048,
            live_scoped=True,
            scope=scope,
        )

        parsed: dict[str, Any] | None = None
        parse_error: str | None = None
        try:
            parsed = extract_answer_json(run["raw_answer"])
        except ValueError as exc:
            parse_error = str(exc)

        mode_results[mode] = {
            "mode": mode,
            **run,
            "parsed": parsed,
            "parse_error": parse_error,
        }

    deltas: dict[str, int] | None = None
    if "atlas" in mode_results and "grep_only" in mode_results:
        atlas_res = mode_results["atlas"]
        grep_res = mode_results["grep_only"]
        deltas = {
            "steps": atlas_res["steps"] - grep_res["steps"],
            "input_tokens": atlas_res["input_tokens"] - grep_res["input_tokens"],
            "output_tokens": atlas_res["output_tokens"] - grep_res["output_tokens"],
            "total_tokens": atlas_res["total_tokens"] - grep_res["total_tokens"],
        }

    return {
        "repo_name": resolved_repo.name,
        "provider": getattr(model_client, "provider_name", "custom"),
        "model": getattr(model_client, "model_id", ""),
        "question": question.strip(),
        "scope": scope.strip() if scope and scope.strip() else None,
        "modes": mode_results,
        "deltas": deltas,
    }


def _resolve_repo_dir(repos_dir: Path | Mapping[str, Path], repo_name: str) -> Path:
    if isinstance(repos_dir, Mapping):
        if repo_name not in repos_dir:
            raise FileNotFoundError(f"Missing checkout path for repository {repo_name!r}.")
        repo_dir = Path(repos_dir[repo_name])
    else:
        repo_dir = Path(repos_dir) / repo_name
    if not repo_dir.is_dir():
        raise FileNotFoundError(f"Repository checkout not found for {repo_name!r}: {repo_dir}")
    return repo_dir


def _verify_repo_sha(repo_name: str, repo_dir: Path, expected_sha: str) -> None:
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if proc.returncode != 0:
        raise EvalGovernanceError(
            f"Failed to read git HEAD for {repo_name!r} at {repo_dir}: {proc.stderr.strip()}"
        )
    actual_sha = proc.stdout.strip()
    if actual_sha != expected_sha:
        raise EvalGovernanceError(
            f"Repository {repo_name!r} SHA mismatch at {repo_dir}: "
            f"expected {expected_sha}, got {actual_sha}"
        )


def _ensure_atlas_built(repo_dir: Path, expected_graph_hash: str | None = None) -> None:
    graph_path = repo_dir / ".atlas" / "graph.json"
    codemap_path = repo_dir / "CODEMAP.md"
    if graph_path.is_file() and codemap_path.is_file():
        if expected_graph_hash is None:
            return
        try:
            recorded = json.loads(graph_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            recorded = {}
        if recorded.get("graph_hash") == expected_graph_hash:
            return
    proc = subprocess.run(
        [sys.executable, "-m", "atlas", "build", str(repo_dir)],
        cwd=str(repo_dir),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=build_atlas_env(),
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"`atlas build` failed for {repo_dir} (exit {proc.returncode}): {proc.stderr.strip()}"
        )


def _select_tasks(all_tasks: list[dict[str, Any]], task_ids: Sequence[str] | None) -> list[dict[str, Any]]:
    if task_ids is None:
        return list(all_tasks)
    requested = list(task_ids)
    by_id = {task["id"]: task for task in all_tasks}
    unknown = [tid for tid in requested if tid not in by_id]
    if unknown:
        raise ValueError(f"Unknown task IDs: {', '.join(unknown)}")
    selected = [by_id[tid] for tid in requested]
    if not selected:
        raise ValueError("No tasks selected for evaluation.")
    return selected


def run_suite(
    repos_dir: Path | Mapping[str, Path],
    *,
    eval_dir: Path = DEFAULT_EVAL_DIR,
    model_client: ModelClient | None = None,
    provider: str = "anthropic",
    model_id: str | None = None,
    task_ids: Sequence[str] | None = None,
    verify_shas: bool = True,
    allow_unfrozen: bool = False,
    allow_model_override: bool = False,
    ensure_atlas_build: bool = True,
    output_path: Path | None = None,
) -> dict[str, Any]:
    """Verify governance invariants, run all selected tasks in both modes, and summarize."""

    freeze_result = verify_freeze(eval_dir, require_frozen=not allow_unfrozen)
    if not freeze_result.ok:
        raise EvalGovernanceError(
            "Eval Suite freeze verification failed: " + "; ".join(freeze_result.errors)
        )

    prompts = _load_json(eval_dir / "prompts.json")
    rubric = _load_json(eval_dir / "rubric.json")
    repos_cfg = _load_json(eval_dir / "repos.json")["repos"]
    tasks_cfg = _load_json(eval_dir / "tasks.json")["tasks"]

    fixed_model = str(prompts["fixed_model_version"])
    if model_client is not None:
        effective_model = model_id or getattr(model_client, "model_id", fixed_model)
    elif model_id is not None:
        effective_model = model_id
    elif provider.strip().lower() == "gemini" and allow_model_override:
        effective_model = DEFAULT_GEMINI_MODEL
    elif provider.strip().lower() == "groq" and allow_model_override:
        effective_model = DEFAULT_GROQ_MODEL
    else:
        effective_model = fixed_model

    if effective_model != fixed_model and not allow_model_override:
        raise EvalGovernanceError(
            f"Model version mismatch: suite requires {fixed_model!r}, got {effective_model!r} "
            "(pass allow_model_override=True to override)."
        )

    active_client = (
        model_client
        if model_client is not None
        else create_model_client(provider, effective_model)
    )

    selected_tasks = _select_tasks(tasks_cfg, task_ids)
    repo_dirs: dict[str, Path] = {}
    for task in selected_tasks:
        repo_name = task["repo"]
        if repo_name in repo_dirs:
            continue
        repo_dir = _resolve_repo_dir(repos_dir, repo_name)
        expected_sha = repos_cfg.get(repo_name, {}).get("sha") or task["repo_sha"]
        expected_graph_hash = (
            repos_cfg.get(repo_name, {}).get("atlas_build", {}).get("graph_hash")
        )
        if verify_shas:
            _verify_repo_sha(repo_name, repo_dir, expected_sha)
        if ensure_atlas_build:
            _ensure_atlas_built(repo_dir, expected_graph_hash=expected_graph_hash)
        repo_dirs[repo_name] = repo_dir

    results: list[dict[str, Any]] = []
    for task in selected_tasks:
        repo_dir = repo_dirs[task["repo"]]
        for mode in ("atlas", "grep_only"):
            results.append(
                run_task(
                    task,
                    mode=mode,
                    repo_dir=repo_dir,
                    model_client=active_client,
                    prompts=prompts,
                    rubric=rubric,
                )
            )

    summary = summarize_scoreboard(results, rubric)
    scoreboard: dict[str, Any] = {
        "schema_version": 1,
        "provider": getattr(active_client, "provider_name", provider),
        "model": effective_model,
        "freeze_status": freeze_result.status,
        "freeze_hash": freeze_result.freeze_hash,
        "task_count": len(selected_tasks),
        "modes": summary["modes"],
        "by_repo": summary["by_repo"],
        "deltas": summary["deltas"],
        "results": results,
    }

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(scoreboard, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    return scoreboard


def _parse_task_ids(raw_items: list[str] | None) -> list[str] | None:
    if not raw_items:
        return None
    parsed: list[str] = []
    for item in raw_items:
        for piece in item.split(","):
            cleaned = piece.strip()
            if cleaned:
                parsed.append(cleaned)
    return parsed or None


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m eval.runner",
        description="Run the frozen Atlas Eval Suite in `atlas` and `grep_only` modes.",
    )
    parser.add_argument(
        "--repos-dir",
        type=Path,
        required=True,
        help="Directory containing pinned repository checkouts (`typer/`, `zod/`, `hono/`).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional output path to write the JSON scoreboard.",
    )
    parser.add_argument(
        "--eval-dir",
        type=Path,
        default=DEFAULT_EVAL_DIR,
        help="Directory containing Eval Suite artifacts (default: eval/).",
    )
    parser.add_argument(
        "--provider",
        default="anthropic",
        help="Model provider (`anthropic`, `openai`, `gemini`, `groq`; default: anthropic).",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Model ID override (defaults to prompts.json `fixed_model_version`).",
    )
    parser.add_argument(
        "--tasks",
        nargs="+",
        default=None,
        help="Optional subset of task IDs (space- or comma-separated).",
    )
    parser.add_argument(
        "--skip-sha-check",
        action="store_true",
        help="Skip `git rev-parse HEAD` verification against pinned SHAs.",
    )
    parser.add_argument(
        "--allow-unfrozen",
        action="store_true",
        help="Permit running when FREEZE.json has a valid reviewed `unfrozen` status.",
    )
    parser.add_argument(
        "--allow-model-override",
        action="store_true",
        help="Permit running with a model different from `fixed_model_version`.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        scoreboard = run_suite(
            args.repos_dir,
            eval_dir=args.eval_dir,
            provider=args.provider,
            model_id=args.model,
            task_ids=_parse_task_ids(args.tasks),
            verify_shas=not args.skip_sha_check,
            allow_unfrozen=args.allow_unfrozen,
            allow_model_override=args.allow_model_override,
            output_path=args.output,
        )
    except (EvalGovernanceError, ValueError, FileNotFoundError, RuntimeError) as exc:
        print(f"eval.runner: error: {exc}", file=sys.stderr)
        return 1

    if args.output is not None:
        print(f"eval.runner: wrote scoreboard to {args.output}")
    else:
        print(json.dumps(scoreboard, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
