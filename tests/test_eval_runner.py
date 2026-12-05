"""Tests for the Eval Suite runner, workspace tool adapters, and scoring rubric."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.support import copy_fixture, run_atlas

ROOT = Path(__file__).resolve().parents[1]
EVAL_DIR = ROOT / "eval"


def _run_runner_cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT)
    return subprocess.run(
        [sys.executable, "-m", "eval.runner", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )


def _built_python_repo(tmp_path: Path) -> Path:
    repo = copy_fixture(tmp_path, "python_repo")
    result = run_atlas("build", cwd=repo)
    assert result.returncode == 0, result.stderr
    return repo


def test_atlas_workspace_tools_queries_serve_and_blocks_raw_atlas_and_escapes(
    tmp_path: Path,
) -> None:
    from eval.tools import AtlasWorkspaceTools

    repo = _built_python_repo(tmp_path)
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("top-secret\n", encoding="utf-8")

    symlink_path = repo / "escape_link.txt"
    try:
        symlink_path.symlink_to(outside)
        has_symlink = True
    except OSError:
        has_symlink = False

    with AtlasWorkspaceTools(repo) as tools:
        entries = tools.list_entries()
        assert entries["count"] >= 3
        cli_targets = [e["target"] for e in entries["groups"]["cli"]]
        assert "symbol:app.py#run" in cli_targets

        resolved = tools.resolve_symbol("symbol:app.py#add")
        assert resolved["found"] is True
        assert resolved["symbol"]["path"] == "app.py"

        callees = tools.get_callees("symbol:app.py#run", depth=2)
        callee_ids = {node["id"] for node in callees["nodes"]}
        assert "symbol:app.py#add" in callee_ids
        assert "symbol:util.py#helper" in callee_ids

        callers = tools.get_callers("symbol:util.py#helper", depth=1)
        caller_ids = {node["id"] for node in callers["nodes"]}
        assert "symbol:app.py#add" in caller_ids

        sigs = tools.search_signatures("def add(")
        assert sigs["count"] == 1
        assert sigs["matches"][0]["id"] == "symbol:app.py#add"

        codemap = tools.read_codemap()
        assert codemap["path"] == "CODEMAP.md"
        assert "app.py" in codemap["content"]

        snippet = tools.read_file("util.py", start_line=4, end_line=5)
        assert snippet["path"] == "util.py"
        assert snippet["start_line"] == 4
        assert snippet["end_line"] == 5
        assert "def helper" in snippet["content"]

        for forbidden in (".atlas/graph.json", "./.atlas/graph.json", "app.py/../../outside_secret.txt", "../outside_secret.txt", str(outside), "/etc/passwd"):
            with pytest.raises((PermissionError, ValueError)) as exc_info:
                tools.read_file(forbidden)
            assert str(outside) not in str(exc_info.value)

        if has_symlink:
            with pytest.raises((PermissionError, ValueError)):
                tools.read_file("escape_link.txt")


def test_grep_workspace_tools_excludes_and_blocks_codemap_and_atlas(
    tmp_path: Path,
) -> None:
    from eval.tools import GrepWorkspaceTools

    repo = _built_python_repo(tmp_path)
    assert (repo / "CODEMAP.md").is_file()
    assert (repo / ".atlas" / "graph.json").is_file()

    outside = tmp_path / "outside.py"
    outside.write_text("def secret(): pass\n", encoding="utf-8")

    with GrepWorkspaceTools(repo) as tools:
        listed = tools.list_files()
        assert "app.py" in listed["files"]
        assert "util.py" in listed["files"]
        assert "CODEMAP.md" not in listed["files"]
        assert not any(p.startswith(".atlas") for p in listed["files"])

        py_only = tools.list_files(glob="*.py", limit=10)
        assert py_only["files"] == ["app.py", "util.py"]

        hits = tools.grep_search(r"def helper\(")
        assert len(hits["matches"]) == 1
        assert hits["matches"][0]["path"] == "util.py"
        assert hits["matches"][0]["line"] == 4

        root_hits = tools.grep_search(r"def add\(", path=".")
        assert len(root_hits["matches"]) == 1
        assert root_hits["matches"][0]["path"] == "app.py"

        # Grep across whole repo must never leak matches from CODEMAP.md or .atlas/.
        graph_hits = tools.grep_search("sha256:")
        assert not any(m["path"] == "CODEMAP.md" or m["path"].startswith(".atlas") for m in graph_hits["matches"])

        snippet = tools.read_file("app.py", start_line=16, end_line=17)
        assert "def add(" in snippet["content"]

        for forbidden in ("CODEMAP.md", "./CODEMAP.md", ".atlas/graph.json", "../outside.py", str(outside)):
            with pytest.raises((PermissionError, ValueError)):
                tools.read_file(forbidden)
            with pytest.raises((PermissionError, ValueError)):
                tools.grep_search(".*", path=forbidden)

        with pytest.raises(FileNotFoundError):
            tools.grep_search("def", path="nonexistent/dir")


def test_scoring_handles_all_categories_partial_scores_and_malformed_answers() -> None:
    from eval.scoring import extract_answer_json, score_task_response, summarize_scoreboard

    rubric = json.loads((EVAL_DIR / "rubric.json").read_text(encoding="utf-8"))

    # Fenced JSON extraction + trailing braces in prose + path normalization.
    fenced = 'Here is the result:\n```json\n{"symbols":["symbol:a.py#foo","symbol:b.py#bar"],"call_chain":[],"signatures":{},"files":["./a.py"],"explanation":"ok"}\n```'
    extracted = extract_answer_json(fenced)
    assert extracted["symbols"] == ["symbol:a.py#foo", "symbol:b.py#bar"]

    prose_with_trailing_braces = (
        '{"symbols":["symbol:a.py#foo"],"call_chain":[],"signatures":{},"files":["a.py"],"explanation":"ok"}\n'
        "Note: ignore {placeholder} in trailing commentary."
    )
    assert extract_answer_json(prose_with_trailing_braces)["symbols"] == ["symbol:a.py#foo"]

    with pytest.raises(ValueError):
        extract_answer_json("not valid json at all")

    symbol_task = {
        "id": "t-sym",
        "repo": "r1",
        "category": "symbol",
        "expected_evidence": {
            "kind": "symbol",
            "symbols": ["symbol:a.py#foo", "symbol:b.py#bar"],
            "file_paths": ["a.py"],
        },
    }
    sym_exact = score_task_response(symbol_task, fenced, rubric)
    assert sym_exact["accuracy"] == pytest.approx(1.0)
    assert sym_exact["passed"] is True

    sym_partial = score_task_response(
        symbol_task,
        json.dumps({"symbols": ["symbol:a.py#foo"], "call_chain": [], "signatures": {}, "files": ["a.py"], "explanation": "partial"}),
        rubric,
    )
    assert sym_partial["accuracy"] == pytest.approx(0.65)
    assert sym_partial["passed"] is False

    chain_task = {
        "id": "t-chain",
        "repo": "r1",
        "category": "call_chain",
        "expected_evidence": {
            "kind": "call_chain",
            "call_chain": ["symbol:a.py#start", "symbol:a.py#mid", "symbol:b.py#end"],
            "symbols": ["symbol:b.py#end"],
            "file_paths": ["a.py", "b.py"],
        },
    }
    chain_pass = score_task_response(
        chain_task,
        json.dumps({
            "symbols": ["symbol:b.py#end"],
            "call_chain": ["symbol:a.py#entry", "symbol:a.py#start", "symbol:a.py#mid", "symbol:b.py#end"],
            "signatures": {},
            "files": ["./a.py", "b.py"],
            "explanation": "traced",
        }),
        rubric,
    )
    assert chain_pass["accuracy"] == pytest.approx(1.0)
    assert chain_pass["passed"] is True

    chain_broken = score_task_response(
        chain_task,
        json.dumps({
            "symbols": ["symbol:b.py#end"],
            "call_chain": ["symbol:a.py#start", "symbol:a.py#extra", "symbol:a.py#mid", "symbol:b.py#end"],
            "signatures": {},
            "files": ["a.py", "b.py"],
            "explanation": "gap",
        }),
        rubric,
    )
    assert chain_broken["accuracy"] == pytest.approx(0.4)
    assert chain_broken["passed"] is False

    sig_task = {
        "id": "t-sig",
        "repo": "r1",
        "category": "signature",
        "expected_evidence": {
            "kind": "signature",
            "symbols": ["symbol:a.py#fn"],
            "file_paths": ["a.py"],
            "signatures": {"symbol:a.py#fn": "def fn( x: int, y: str = '' ) -> bool"},
        },
    }
    sig_pass = score_task_response(
        sig_task,
        json.dumps({
            "symbols": ["symbol:a.py#fn"],
            "call_chain": [],
            "signatures": {"symbol:a.py#fn": "def fn(x: int, y: str = '') -> bool"},
            "files": ["a.py"],
            "explanation": "sig",
        }),
        rubric,
    )
    assert sig_pass["accuracy"] == pytest.approx(1.0)
    assert sig_pass["passed"] is True

    sig_missing_explanation = score_task_response(
        sig_task,
        json.dumps({
            "symbols": ["symbol:a.py#fn"],
            "call_chain": [],
            "signatures": {"symbol:a.py#fn": "def fn(x: int, y: str = '') -> bool"},
            "files": ["a.py"],
        }),
        rubric,
    )
    assert sig_missing_explanation["accuracy"] == pytest.approx(1.0)
    assert sig_missing_explanation["missing_fields"] == ["explanation"]
    assert sig_missing_explanation["passed"] is False

    malformed = score_task_response(sig_task, "{bad json", rubric)
    assert malformed["accuracy"] == 0.0
    assert malformed["passed"] is False
    assert malformed["parse_error"]

    scoreboard = summarize_scoreboard(
        [
            {"task_id": "t-sym", "repo": "r1", "category": "symbol", "mode": "atlas", "accuracy": 1.0, "passed": True, "steps": 2, "input_tokens": 100, "output_tokens": 20, "total_tokens": 120},
            {"task_id": "t-sym", "repo": "r1", "category": "symbol", "mode": "grep_only", "accuracy": 0.5, "passed": False, "steps": 6, "input_tokens": 400, "output_tokens": 80, "total_tokens": 480},
        ],
        rubric,
    )
    assert scoreboard["modes"]["atlas"] == {
        "task_count": 1,
        "accuracy": 1.0,
        "passed": 1,
        "steps": 2,
        "input_tokens": 100,
        "output_tokens": 20,
        "total_tokens": 120,
    }
    assert scoreboard["modes"]["grep_only"]["passed"] == 0
    assert scoreboard["by_repo"]["r1"]["atlas"]["steps"] == 2
    assert scoreboard["by_repo"]["r1"]["grep_only"]["steps"] == 6
    assert scoreboard["deltas"]["accuracy"] == pytest.approx(0.5)
    assert scoreboard["deltas"]["steps"] == -4
    assert scoreboard["deltas"]["total_tokens"] == -360


def test_model_clients_scripted_factory_and_provider_http_adapters() -> None:
    from eval.models import (
        AnthropicModelClient,
        GeminiModelClient,
        ModelResponse,
        ScriptedModelClient,
        ToolCall,
        create_model_client,
    )

    scripted = ScriptedModelClient(
        [
            ModelResponse(
                text="",
                tool_calls=[ToolCall(id="tc-1", name="list_entries", arguments={})],
                input_tokens=10,
                output_tokens=5,
            ),
            ModelResponse(text='{"symbols": []}', tool_calls=[], input_tokens=20, output_tokens=15),
        ],
        model_id="claude-sonnet-4-20250514",
    )
    first = scripted.generate(system_prompt="sys", messages=[{"role": "user", "content": "hi"}], tools=[])
    assert first.tool_calls[0].name == "list_entries"
    second = scripted.generate(system_prompt="sys", messages=[{"role": "user", "content": "hi"}], tools=[])
    assert second.text == '{"symbols": []}'

    with pytest.raises(ValueError):
        create_model_client("unknown-provider", "m1")

    captured: list[tuple[str, dict, dict]] = []

    def fake_anthropic(url: str, headers: dict, payload: dict) -> dict:
        captured.append((url, headers, payload))
        return {
            "content": [
                {"type": "text", "text": "Checking symbol"},
                {"type": "tool_use", "id": "toolu_1", "name": "resolve_symbol", "input": {"query": "add"}},
            ],
            "usage": {"input_tokens": 50, "output_tokens": 12},
            "stop_reason": "tool_use",
        }

    anthropic_client = create_model_client(
        "anthropic",
        "claude-sonnet-4-20250514",
        api_key="test-ant-key",
        transport=fake_anthropic,
    )
    assert isinstance(anthropic_client, AnthropicModelClient)
    ant_resp = anthropic_client.generate(
        system_prompt="sys",
        messages=[
            {"role": "user", "content": "q"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c0", "name": "list_entries", "arguments": {}}]},
            {"role": "tool", "tool_call_id": "c0", "name": "list_entries", "content": "{}"},
        ],
        tools=[{"name": "resolve_symbol", "description": "desc", "inputSchema": {"type": "object", "properties": {}}}],
    )
    assert ant_resp.tool_calls == [ToolCall(id="toolu_1", name="resolve_symbol", arguments={"query": "add"})]
    assert ant_resp.input_tokens == 50
    assert ant_resp.output_tokens == 12
    assert captured[0][1]["x-api-key"] == "test-ant-key"
    assert captured[0][2]["messages"][-1]["content"][0]["type"] == "tool_result"

    def fake_openai(url: str, headers: dict, payload: dict) -> dict:
        return {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {"id": "call_1", "type": "function", "function": {"name": "grep_search", "arguments": '{"pattern":"def"}'}},
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ],
            "usage": {"prompt_tokens": 40, "completion_tokens": 8},
        }

    openai_client = create_model_client("openai", "gpt-4o", api_key="test-oai-key", transport=fake_openai)
    oai_resp = openai_client.generate(system_prompt="sys", messages=[{"role": "user", "content": "q"}], tools=[])
    assert oai_resp.tool_calls == [ToolCall(id="call_1", name="grep_search", arguments={"pattern": "def"})]
    assert oai_resp.input_tokens == 40
    assert oai_resp.output_tokens == 8

    def fake_gemini(url: str, headers: dict, payload: dict) -> dict:
        return {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {"functionCall": {"name": "read_file", "args": {"path": "app.py"}}},
                        ]
                    },
                    "finishReason": "STOP",
                }
            ],
            "usageMetadata": {"promptTokenCount": 30, "candidatesTokenCount": 9},
        }

    gemini_client = create_model_client("gemini", "gemini-2.5-pro", api_key="test-gem-key", transport=fake_gemini)
    assert isinstance(gemini_client, GeminiModelClient)
    gem_resp = gemini_client.generate(system_prompt="sys", messages=[{"role": "user", "content": "q"}], tools=[])
    assert len(gem_resp.tool_calls) == 1
    assert gem_resp.tool_calls[0].name == "read_file"
    assert gem_resp.tool_calls[0].arguments == {"path": "app.py"}
    assert gem_resp.input_tokens == 30
    assert gem_resp.output_tokens == 9


def _make_git_repo_with_head(repo_dir: Path) -> str:
    subprocess.run(["git", "init"], cwd=repo_dir, check=True, capture_output=True, text=True)
    subprocess.run(["git", "config", "user.email", "eval@example.com"], cwd=repo_dir, check=True, capture_output=True, text=True)
    subprocess.run(["git", "config", "user.name", "Eval Test"], cwd=repo_dir, check=True, capture_output=True, text=True)
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True, text=True)
    subprocess.run(["git", "commit", "-m", "fixture"], cwd=repo_dir, check=True, capture_output=True, text=True)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_dir, check=True, capture_output=True, text=True)
    return head.stdout.strip()


def _build_fixture_eval_dir(
    tmp_path: Path, repo_sha: str, expected_graph_hash: str | None = None
) -> Path:
    from eval.freeze import write_freeze_record

    eval_dir = tmp_path / "eval"
    eval_dir.mkdir(parents=True, exist_ok=True)
    for name in ("prompts.json", "rubric.json"):
        (eval_dir / name).write_text((EVAL_DIR / name).read_text(encoding="utf-8"), encoding="utf-8")

    repo_entry: dict[str, object] = {
        "name": "python_repo",
        "sha": repo_sha,
    }
    if expected_graph_hash is not None:
        repo_entry["atlas_build"] = {"graph_hash": expected_graph_hash}
    repos_payload = {
        "schema_version": 1,
        "repos": {"python_repo": repo_entry},
    }
    (eval_dir / "repos.json").write_text(json.dumps(repos_payload, indent=2) + "\n", encoding="utf-8")

    tasks_payload = {
        "schema_version": 1,
        "tasks": [
            {
                "id": "py-01",
                "repo": "python_repo",
                "repo_sha": repo_sha,
                "category": "call_chain",
                "start_entry": {
                    "id": "entry:cli:run",
                    "name": "run",
                    "kind": "cli",
                    "target": "symbol:app.py#run",
                    "path": "app.py",
                    "line": 42,
                },
                "question": "Trace from run through add to helper.",
                "expected_evidence": {
                    "kind": "call_chain",
                    "call_chain": [
                        "symbol:app.py#run",
                        "symbol:app.py#add",
                        "symbol:util.py#helper",
                    ],
                    "symbols": ["symbol:util.py#helper"],
                    "file_paths": ["app.py", "util.py"],
                },
            }
        ],
    }
    (eval_dir / "tasks.json").write_text(json.dumps(tasks_payload, indent=2) + "\n", encoding="utf-8")
    write_freeze_record(eval_dir, status="frozen")
    return eval_dir


def test_run_task_executes_tool_loop_and_enforces_max_steps(tmp_path: Path) -> None:
    from eval.models import ModelResponse, ScriptedModelClient, ToolCall
    from eval.runner import run_task

    repo = _built_python_repo(tmp_path)
    prompts = json.loads((EVAL_DIR / "prompts.json").read_text(encoding="utf-8"))
    rubric = json.loads((EVAL_DIR / "rubric.json").read_text(encoding="utf-8"))

    task = {
        "id": "py-01",
        "repo": "python_repo",
        "repo_sha": "0" * 40,
        "category": "call_chain",
        "start_entry": {"id": "entry:cli:run", "name": "run", "kind": "cli", "target": "symbol:app.py#run", "path": "app.py", "line": 42},
        "question": "Trace run -> add -> helper",
        "expected_evidence": {
            "kind": "call_chain",
            "call_chain": ["symbol:app.py#run", "symbol:app.py#add", "symbol:util.py#helper"],
            "symbols": ["symbol:util.py#helper"],
            "file_paths": ["app.py", "util.py"],
        },
    }

    client = ScriptedModelClient(
        [
            ModelResponse(
                tool_calls=[ToolCall(id="1", name="get_callees", arguments={"symbol": "symbol:app.py#run", "depth": 2})],
                input_tokens=100,
                output_tokens=20,
            ),
            ModelResponse(
                text=json.dumps({
                    "symbols": ["symbol:util.py#helper"],
                    "call_chain": ["symbol:app.py#run", "symbol:app.py#add", "symbol:util.py#helper"],
                    "signatures": {},
                    "files": ["app.py", "util.py"],
                    "explanation": "Verified via get_callees.",
                }),
                input_tokens=150,
                output_tokens=40,
            ),
        ]
    )
    result = run_task(task, mode="atlas", repo_dir=repo, model_client=client, prompts=prompts, rubric=rubric)
    assert result["passed"] is True
    assert result["accuracy"] == pytest.approx(1.0)
    assert result["steps"] == 2
    assert result["input_tokens"] == 250
    assert result["output_tokens"] == 60
    assert result["total_tokens"] == 310
    assert result["error"] is None
    assert len(result["tool_calls"]) == 1
    assert result["tool_calls"][0]["name"] == "get_callees"

    # Max-steps exhaustion must stop cleanly and record an error.
    capped_prompts = dict(prompts, max_steps=2)
    infinite_client = ScriptedModelClient(
        handler=lambda **_: ModelResponse(
            tool_calls=[ToolCall(id="loop", name="list_entries", arguments={})],
            input_tokens=10,
            output_tokens=5,
        )
    )
    capped_result = run_task(task, mode="atlas", repo_dir=repo, model_client=infinite_client, prompts=capped_prompts, rubric=rubric)
    assert capped_result["steps"] == 2
    assert capped_result["passed"] is False
    assert capped_result["error"] is not None
    assert "max_steps" in capped_result["error"]


def test_run_suite_dual_mode_end_to_end_and_governance_checks(tmp_path: Path) -> None:
    from eval.freeze import write_freeze_record
    from eval.models import ModelResponse, ScriptedModelClient, ToolCall
    from eval.runner import EvalGovernanceError, run_suite

    repos_dir = tmp_path / "repos"
    repos_dir.mkdir()
    repo_dir = copy_fixture(repos_dir, "python_repo")
    head_sha = _make_git_repo_with_head(repo_dir)
    eval_dir = _build_fixture_eval_dir(tmp_path, head_sha)

    def dual_mode_handler(*, system_prompt: str, messages: list[dict], tools: list[dict], call_index: int, **_) -> ModelResponse:
        tool_names = {t["name"] for t in tools}
        has_tool_result = any(m["role"] == "tool" for m in messages)
        if not has_tool_result:
            if "get_callees" in tool_names:
                return ModelResponse(
                    tool_calls=[ToolCall(id="a1", name="get_callees", arguments={"symbol": "symbol:app.py#run", "depth": 2})],
                    input_tokens=80,
                    output_tokens=15,
                )
            return ModelResponse(
                tool_calls=[ToolCall(id="g1", name="grep_search", arguments={"pattern": "def helper"})],
                input_tokens=120,
                output_tokens=20,
            )
        if "get_callees" in tool_names:
            tool_payload = json.loads(messages[-1]["content"])
            node_ids = {n["id"] for n in tool_payload["nodes"]}
            assert "symbol:util.py#helper" in node_ids
            return ModelResponse(
                text=json.dumps({
                    "symbols": ["symbol:util.py#helper"],
                    "call_chain": ["symbol:app.py#run", "symbol:app.py#add", "symbol:util.py#helper"],
                    "signatures": {},
                    "files": ["app.py", "util.py"],
                    "explanation": "From Atlas.",
                }),
                input_tokens=110,
                output_tokens=30,
            )
        return ModelResponse(
            text=json.dumps({
                "symbols": ["symbol:util.py#helper"],
                "call_chain": ["symbol:app.py#run", "symbol:util.py#add"],
                "signatures": {},
                "files": ["util.py"],
                "explanation": "Incomplete grep.",
            }),
            input_tokens=200,
            output_tokens=35,
        )

    out_file = tmp_path / "scoreboard.json"
    client = ScriptedModelClient(handler=dual_mode_handler)
    scoreboard = run_suite(
        repos_dir=repos_dir,
        eval_dir=eval_dir,
        model_client=client,
        output_path=out_file,
    )

    assert (repo_dir / ".atlas" / "graph.json").is_file()
    assert out_file.is_file()
    written = json.loads(out_file.read_text(encoding="utf-8"))
    assert written["provider"] == "scripted"
    assert written["freeze_hash"].startswith("sha256:")
    assert written["modes"]["atlas"]["passed"] == 1
    assert written["modes"]["grep_only"]["passed"] == 0
    assert written["deltas"]["passed"] == 1
    assert len(written["results"]) == 2
    assert scoreboard["task_count"] == 1

    # Stale graph_hash must trigger rebuild when expected hash is configured.
    fresh_graph_hash = json.loads((repo_dir / ".atlas" / "graph.json").read_text(encoding="utf-8"))["graph_hash"]
    (repo_dir / ".atlas" / "graph.json").write_text(
        json.dumps({"schema_version": 1, "graph_hash": "sha256:stale"}),
        encoding="utf-8",
    )
    hashed_eval_dir = _build_fixture_eval_dir(tmp_path / "hashed", head_sha, expected_graph_hash=fresh_graph_hash)
    run_suite(repos_dir=repos_dir, eval_dir=hashed_eval_dir, model_client=client)
    rebuilt_hash = json.loads((repo_dir / ".atlas" / "graph.json").read_text(encoding="utf-8"))["graph_hash"]
    assert rebuilt_hash == fresh_graph_hash

    # 1. Model version mismatch rejected unless allow_model_override=True.
    wrong_model = ScriptedModelClient(handler=dual_mode_handler, model_id="gpt-4o")
    with pytest.raises(EvalGovernanceError):
        run_suite(repos_dir=repos_dir, eval_dir=eval_dir, model_client=wrong_model)

    override_board = run_suite(
        repos_dir=repos_dir,
        eval_dir=eval_dir,
        model_client=wrong_model,
        allow_model_override=True,
    )
    assert override_board["model"] == "gpt-4o"

    # 2. SHA mismatch rejected unless verify_shas=False.
    (repo_dir / "README.md").write_text("modified\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo_dir, check=True, capture_output=True, text=True)
    subprocess.run(["git", "commit", "-m", "drift sha"], cwd=repo_dir, check=True, capture_output=True, text=True)

    with pytest.raises(EvalGovernanceError):
        run_suite(repos_dir=repos_dir, eval_dir=eval_dir, model_client=client)

    skipped_board = run_suite(
        repos_dir=repos_dir,
        eval_dir=eval_dir,
        model_client=client,
        verify_shas=False,
    )
    assert skipped_board["task_count"] == 1

    # 3. Reviewed unfreeze rejected unless allow_unfrozen=True; tampered rejected always.
    write_freeze_record(
        eval_dir,
        status="unfrozen",
        unfreeze_reason="Test reviewed unfreeze",
        reviewed_by="reviewer",
    )
    with pytest.raises(EvalGovernanceError):
        run_suite(repos_dir=repos_dir, eval_dir=eval_dir, model_client=client, verify_shas=False)

    unfrozen_board = run_suite(
        repos_dir=repos_dir,
        eval_dir=eval_dir,
        model_client=client,
        verify_shas=False,
        allow_unfrozen=True,
    )
    assert unfrozen_board["freeze_status"] == "unfrozen"

    # Tamper frozen record -> CLI exits non-zero.
    write_freeze_record(eval_dir, status="frozen")
    tasks_data = json.loads((eval_dir / "tasks.json").read_text(encoding="utf-8"))
    tasks_data["tasks"][0]["question"] = "tampered!"
    (eval_dir / "tasks.json").write_text(json.dumps(tasks_data) + "\n", encoding="utf-8")

    help_proc = _run_runner_cli("--help")
    assert help_proc.returncode == 0
    assert "--repos-dir" in help_proc.stdout

    proc = _run_runner_cli("--repos-dir", str(repos_dir), "--eval-dir", str(eval_dir))
    assert proc.returncode == 1
    assert "freeze" in proc.stderr.lower()




