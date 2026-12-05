"""Deterministic rubric scoring and scoreboard aggregation for the Eval Suite."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

DEFAULT_RUBRIC_PATH = Path(__file__).resolve().parent / "rubric.json"
_FENCED_BLOCK_RE = re.compile(r"```(?:json)?\s*\n?(.*?)```", re.DOTALL | re.IGNORECASE)


def load_rubric(path: Path = DEFAULT_RUBRIC_PATH) -> dict[str, Any]:
    """Load the frozen Eval Suite rubric JSON."""

    return json.loads(path.read_text(encoding="utf-8"))


def normalize_path(path: str) -> str:
    """Normalize a repo-relative path to POSIX form without leading `./`."""

    normalized = path.strip().replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized


def normalize_signature(text: str) -> str:
    """Collapse whitespace and normalize paren/comma spacing for fair comparison."""

    collapsed = re.sub(r"\s+", " ", text).strip()
    collapsed = re.sub(r"\(\s+", "(", collapsed)
    collapsed = re.sub(r"\s+\)", ")", collapsed)
    collapsed = re.sub(r"\s+,", ",", collapsed)
    return collapsed


def collapse_whitespace(text: str) -> str:
    """Collapse runs of whitespace to single spaces and strip ends."""

    return re.sub(r"\s+", " ", text).strip()


def normalize_symbol(symbol_id: str) -> str:
    """Return canonical symbol ID stripped of surrounding whitespace."""

    return symbol_id.strip()


def extract_answer_json(raw_text: str) -> dict[str, Any]:
    """Parse a JSON object from raw model output or markdown ```json``` fences."""

    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ValueError("Model returned an empty response.")

    stripped = raw_text.strip()
    candidates: list[str] = [stripped]
    for match in _FENCED_BLOCK_RE.finditer(raw_text):
        inner = match.group(1).strip()
        if inner:
            candidates.append(inner)

    decoder = json.JSONDecoder()
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed

    idx = stripped.find("{")
    while idx != -1:
        try:
            parsed, _ = decoder.raw_decode(stripped, idx)
        except json.JSONDecodeError:
            idx = stripped.find("{", idx + 1)
            continue
        if isinstance(parsed, dict):
            return parsed
        idx = stripped.find("{", idx + 1)

    raise ValueError("Could not parse a JSON object from model response.")


def _normalize_list(values: Any, *, is_paths: bool) -> list[str]:
    if not isinstance(values, list):
        return []
    norm_fn = normalize_path if is_paths else normalize_symbol
    return [norm_fn(item) for item in values if isinstance(item, str) and item.strip()]


def _score_fraction_present(expected: Any, actual: Any, *, is_paths: bool) -> float:
    expected_norm = _normalize_list(expected, is_paths=is_paths)
    if not expected_norm:
        return 1.0
    actual_set = set(_normalize_list(actual, is_paths=is_paths))
    hits = sum(1 for item in expected_norm if item in actual_set)
    return hits / len(expected_norm)


def _score_ordered_contiguous_subsequence(expected: Any, actual: Any) -> float:
    expected_norm = _normalize_list(expected, is_paths=False)
    if not expected_norm:
        return 1.0
    actual_norm = _normalize_list(actual, is_paths=False)
    span = len(expected_norm)
    if len(actual_norm) < span:
        return 0.0
    for idx in range(len(actual_norm) - span + 1):
        if actual_norm[idx : idx + span] == expected_norm:
            return 1.0
    return 0.0


def _score_signature_map(expected: Any, actual: Any) -> float:
    if not isinstance(expected, dict) or not expected:
        return 1.0
    if not isinstance(actual, dict):
        return 0.0
    normalized_actual = {
        normalize_symbol(k): v for k, v in actual.items() if isinstance(k, str)
    }
    matched = 0
    for sym_id, expected_sig in expected.items():
        if not isinstance(sym_id, str) or not isinstance(expected_sig, str):
            continue
        actual_sig = normalized_actual.get(normalize_symbol(sym_id))
        if isinstance(actual_sig, str) and normalize_signature(actual_sig) == normalize_signature(expected_sig):
            matched += 1
    return matched / len(expected)


def _evaluate_check(
    check_cfg: dict[str, Any],
    parsed: dict[str, Any],
    evidence: dict[str, Any],
) -> float:
    rule = check_cfg["rule"]
    answer_val = parsed.get(check_cfg["answer_field"])
    expected_val = evidence.get(check_cfg["expected_field"])

    if rule == "fraction_present_in_answer_list":
        return _score_fraction_present(
            expected_val,
            answer_val,
            is_paths=(check_cfg["expected_field"] == "file_paths"),
        )
    if rule == "ordered_contiguous_subsequence":
        return _score_ordered_contiguous_subsequence(expected_val, answer_val)
    if rule == "normalized_signature_map_match":
        return _score_signature_map(expected_val, answer_val)
    raise ValueError(f"Unsupported rubric check rule: {rule!r}")


def score_task_response(
    task: dict[str, Any],
    raw_text: str,
    rubric: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Score one model response against `task['expected_evidence']` and `rubric`."""

    active_rubric = rubric if rubric is not None else load_rubric()
    required_fields = list(active_rubric.get("required_answer_fields", ()))
    pass_threshold = float(active_rubric.get("pass_threshold", 1.0))

    try:
        parsed = extract_answer_json(raw_text)
    except ValueError as exc:
        return {
            "accuracy": 0.0,
            "passed": False,
            "checks": {},
            "parsed_answer": None,
            "parse_error": str(exc),
            "missing_fields": required_fields,
        }

    category = task["category"]
    category_cfg = active_rubric["categories"][category]
    evidence = task["expected_evidence"]

    checks: dict[str, float] = {}
    weighted_sum = 0.0
    for check_name, check_cfg in category_cfg["checks"].items():
        score = _evaluate_check(check_cfg, parsed, evidence)
        checks[check_name] = round(score, 6)
        weighted_sum += score * float(category_cfg["weights"][check_name])

    accuracy = round(weighted_sum, 6)
    missing_fields = [field for field in required_fields if field not in parsed]
    return {
        "accuracy": accuracy,
        "passed": accuracy >= pass_threshold and not missing_fields,
        "checks": checks,
        "parsed_answer": parsed,
        "parse_error": None,
        "missing_fields": missing_fields,
    }


def _aggregate_group(items: list[dict[str, Any]]) -> dict[str, Any]:
    count = len(items)
    if count == 0:
        return {
            "task_count": 0,
            "accuracy": 0.0,
            "passed": 0,
            "steps": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
        }
    return {
        "task_count": count,
        "accuracy": round(sum(float(item["accuracy"]) for item in items) / count, 6),
        "passed": sum(1 for item in items if item.get("passed") is True),
        "steps": sum(int(item["steps"]) for item in items),
        "input_tokens": sum(int(item["input_tokens"]) for item in items),
        "output_tokens": sum(int(item["output_tokens"]) for item in items),
        "total_tokens": sum(int(item["total_tokens"]) for item in items),
    }


def _compute_deltas(atlas_agg: dict[str, Any], grep_agg: dict[str, Any]) -> dict[str, Any]:
    return {
        "accuracy": round(atlas_agg["accuracy"] - grep_agg["accuracy"], 6),
        "passed": atlas_agg["passed"] - grep_agg["passed"],
        "steps": atlas_agg["steps"] - grep_agg["steps"],
        "input_tokens": atlas_agg["input_tokens"] - grep_agg["input_tokens"],
        "output_tokens": atlas_agg["output_tokens"] - grep_agg["output_tokens"],
        "total_tokens": atlas_agg["total_tokens"] - grep_agg["total_tokens"],
    }


def summarize_scoreboard(
    results: list[dict[str, Any]],
    rubric: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Aggregate per-task results into per-mode, per-repo, and delta summaries."""

    active_rubric = rubric if rubric is not None else load_rubric()
    required_metrics = set(active_rubric.get("required_scoreboard_metrics", ()))
    modes_seen = sorted({str(item["mode"]) for item in results})
    mode_summaries = {
        mode: _aggregate_group([item for item in results if item.get("mode") == mode])
        for mode in modes_seen
    }
    for mode_summary in mode_summaries.values():
        missing = required_metrics - set(mode_summary)
        if missing:
            raise ValueError(f"Aggregated scoreboard missing rubric metrics: {sorted(missing)}")

    repos_seen = sorted({str(item["repo"]) for item in results})
    by_repo: dict[str, dict[str, Any]] = {}
    for repo in repos_seen:
        repo_items = [item for item in results if item.get("repo") == repo]
        repo_modes = {
            mode: _aggregate_group([item for item in repo_items if item.get("mode") == mode])
            for mode in modes_seen
        }
        if "atlas" in repo_modes and "grep_only" in repo_modes:
            repo_modes["deltas"] = _compute_deltas(repo_modes["atlas"], repo_modes["grep_only"])
        by_repo[repo] = repo_modes

    deltas: dict[str, Any] | None = None
    if "atlas" in mode_summaries and "grep_only" in mode_summaries:
        deltas = _compute_deltas(mode_summaries["atlas"], mode_summaries["grep_only"])

    return {
        "modes": mode_summaries,
        "by_repo": by_repo,
        "deltas": deltas,
    }
