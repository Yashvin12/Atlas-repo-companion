"""Dual-mode Eval Suite runner and CLI (`python -m eval.runner`)."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from eval.freeze import DEFAULT_EVAL_DIR, verify_freeze
from eval.models import ModelClient, create_model_client
from eval.scoring import score_task_response, summarize_scoreboard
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


def _open_workspace_tools(mode: str, repo_dir: Path, tools: Any | None) -> Any:
    if tools is not None:
        return nullcontext(tools)
    if mode == "atlas":
        return AtlasWorkspaceTools(repo_dir)
    if mode == "grep_only":
        return GrepWorkspaceTools(repo_dir)
    raise ValueError(f"Unsupported eval mode: {mode!r}")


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

    messages: list[dict[str, Any]] = [{"role": "user", "content": user_prompt}]
    recorded_calls: list[dict[str, Any]] = []
    steps = 0
    input_tokens = 0
    output_tokens = 0
    raw_answer = ""
    error: str | None = None

    with _open_workspace_tools(mode, repo_dir, tools) as workspace:
        tool_defs = workspace.tool_definitions()
        for step in range(1, max_steps + 1):
            steps = step
            response = model_client.generate(
                system_prompt=system_prompt,
                messages=messages,
                tools=tool_defs,
                temperature=temperature,
            )
            input_tokens += int(response.input_tokens)
            output_tokens += int(response.output_tokens)

            if not response.tool_calls:
                raw_answer = response.text
                break

            messages.append(
                {
                    "role": "assistant",
                    "content": response.text,
                    "tool_calls": [
                        {"id": tc.id, "name": tc.name, "arguments": tc.arguments}
                        for tc in response.tool_calls
                    ],
                }
            )
            for tc in response.tool_calls:
                result = workspace.call_tool(tc.name, tc.arguments)
                recorded_calls.append(
                    {
                        "step": step,
                        "id": tc.id,
                        "name": tc.name,
                        "arguments": tc.arguments,
                        "error": result.get("error") if isinstance(result, dict) else None,
                    }
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "name": tc.name,
                        "content": json.dumps(result, ensure_ascii=False),
                    }
                )
        else:
            raw_answer = response.text if steps > 0 else ""
            error = f"Exceeded max_steps ({max_steps}) without a final answer."

    score = score_task_response(task, raw_answer, rubric)
    if error is not None and score["passed"]:
        score = dict(score, passed=False)

    total_tokens = input_tokens + output_tokens
    return {
        "task_id": task["id"],
        "repo": task["repo"],
        "category": task["category"],
        "mode": mode,
        "accuracy": score["accuracy"],
        "passed": score["passed"],
        "steps": steps,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        "tool_calls": recorded_calls,
        "raw_answer": raw_answer,
        "score": score,
        "error": error,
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
    else:
        effective_model = model_id or fixed_model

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
        help="Model provider (`anthropic`, `openai`, `gemini`; default: anthropic).",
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
