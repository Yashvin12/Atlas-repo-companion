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


def test_gemini_client_supports_google_api_key_sanitizes_tools_and_preserves_thought_signature(
    monkeypatch,
) -> None:
    from eval.models import GeminiModelClient, create_model_client

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", "google-studio-key")

    seen: list[tuple[str, dict, dict]] = []

    def fake_gemini(url: str, headers: dict, payload: dict) -> dict:
        seen.append((url, headers, payload))
        if len(seen) == 1:
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "internal reasoning", "thought": True},
                                {
                                    "functionCall": {"name": "list_entries", "args": {}},
                                    "thoughtSignature": "sig-123",
                                },
                            ]
                        },
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 4},
            }
        return {
            "candidates": [
                {
                    "content": {"parts": [{"text": '{"symbols": []}'}]},
                    "finishReason": "STOP",
                }
            ],
            "usageMetadata": {"promptTokenCount": 18, "candidatesTokenCount": 6},
        }

    client = GeminiModelClient("gemini-3-flash-preview", transport=fake_gemini)
    first = client.generate(
        system_prompt="sys",
        messages=[{"role": "user", "content": "q"}],
        tools=[
            {
                "name": "list_entries",
                "description": "List entries",
                "inputSchema": {"type": "object", "properties": {}, "required": []},
            },
            {
                "name": "read_file",
                "description": "Read slice",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "start_line": {"type": "integer", "minimum": 1, "default": 1},
                    },
                    "required": ["path"],
                },
            },
        ],
    )
    assert first.text == ""
    assert len(first.tool_calls) == 1
    assert first.tool_calls[0].thought_signature == "sig-123"
    assert seen[0][1]["x-goog-api-key"] == "google-studio-key"

    declarations = seen[0][2]["tools"][0]["functionDeclarations"]
    assert "parameters" not in declarations[0]
    assert "minimum" not in declarations[1]["parameters"]["properties"]["start_line"]
    assert "default" not in declarations[1]["parameters"]["properties"]["start_line"]

    second = client.generate(
        system_prompt="sys",
        messages=[
            {"role": "user", "content": "q"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "gemini-call-2",
                        "name": "list_entries",
                        "arguments": {},
                        "thought_signature": first.tool_calls[0].thought_signature,
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "gemini-call-2", "name": "list_entries", "content": "{}"},
        ],
        tools=[],
    )
    assert second.text == '{"symbols": []}'
    assert seen[1][2]["contents"][1]["parts"][0]["thoughtSignature"] == "sig-123"

    with pytest.raises(ValueError, match="plain ASCII"):
        GeminiModelClient("gemini-3-flash-preview", api_key="bad\u2014key")

    aq_urls: list[str] = []

    def fake_aq(url: str, headers: dict, payload: dict) -> dict:
        aq_urls.append(url)
        return {
            "candidates": [{"content": {"parts": [{"text": '{"symbols": []}'}]}}],
            "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 2},
        }

    aq_client = GeminiModelClient(
        "gemini-2.5-flash",
        api_key="AQ.testAiStudioKey123",
        transport=fake_aq,
    )
    aq_client.generate(system_prompt="sys", messages=[{"role": "user", "content": "q"}], tools=[])
    assert aq_urls[0] == (
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
    )

    groq_calls: list[tuple[str, dict, dict]] = []

    def fake_groq(url: str, headers: dict, payload: dict) -> dict:
        groq_calls.append((url, headers, payload))
        return {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {"id": "call_groq_1", "type": "function", "function": {"name": "list_entries", "arguments": "{}"}},
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ],
            "usage": {"prompt_tokens": 22, "completion_tokens": 7},
        }

    groq_client = create_model_client(
        "groq",
        "openai/gpt-oss-20b",
        api_key="gsk_test_groq_key",
        transport=fake_groq,
    )
    groq_resp = groq_client.generate(system_prompt="sys", messages=[{"role": "user", "content": "q"}], tools=[])
    assert groq_calls[0][0] == "https://api.groq.com/openai/v1/chat/completions"
    assert groq_calls[0][1]["Authorization"] == "Bearer gsk_test_groq_key"
    assert groq_resp.tool_calls[0].name == "list_entries"
    assert groq_resp.input_tokens == 22
    assert groq_resp.output_tokens == 7

    import email.message, io, urllib.error
    from eval.models import _retry_delay_seconds

    hdrs = email.message.Message()
    hdrs["Retry-After"] = "2.5"
    err_with_hdr = urllib.error.HTTPError("https://api.groq.com", 429, "Too Many Requests", hdrs, io.BytesIO(b""))
    assert _retry_delay_seconds(err_with_hdr, "", 0) == pytest.approx(2.9)

    err_with_msg = urllib.error.HTTPError("https://api.groq.com", 429, "Too Many Requests", email.message.Message(), io.BytesIO(b""))
    assert _retry_delay_seconds(err_with_msg, "Please try again in 1.3725s.", 0) == pytest.approx(1.7725)

    from eval.runner import _compact_tool_result

    huge = {"content": "x" * 10000, "path": "CODEMAP.md"}
    compacted = _compact_tool_result(huge, max_chars=2000)
    assert compacted["truncated"] is True
    assert len(json.dumps(compacted)) <= 2000

    hinted = _compact_tool_result(
        {"query": "backend/app/agent/nodes.py", "mode": "substring", "count": 0, "matches": []},
        tool_name="search_signatures",
        arguments={"query": "backend/app/agent/nodes.py"},
    )
    assert "hint" in hinted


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


def test_atlas_search_signatures_path_multiterm_codemap_section_and_compaction(tmp_path: Path) -> None:
    from eval.runner import _compact_tool_result
    from eval.tools import AtlasWorkspaceTools, GrepWorkspaceTools

    repo = _built_python_repo(tmp_path)

    with AtlasWorkspaceTools(repo) as tools:
        # 1. Path filter with empty query lists all symbols in that file.
        all_util = tools.search_signatures(path="util.py")
        assert all_util["count"] >= 2
        assert all(m["path"] == "util.py" for m in all_util["matches"])

        # 2. Multi-term query + case-insensitive matching across signatures.
        multi = tools.search_signatures(query="helper increment", path="util.py")
        ids = {m["id"] for m in multi["matches"]}
        assert "symbol:util.py#helper" in ids
        assert "symbol:util.py#Counter.increment" in ids

        # 3. Passing a file path as `query` resolves symbols in that file.
        by_path_query = tools.search_signatures(query="util.py")
        assert by_path_query["count"] == all_util["count"]

        # 4. Security confinement still blocks `.atlas/` and traversal on `path`.
        for forbidden in (".atlas", "../outside.py"):
            with pytest.raises((PermissionError, ValueError)):
                tools.search_signatures(path=forbidden)

        # 5. list_entries supports optional kind filter.
        routes = tools.list_entries(kind="route")
        assert set(routes["groups"].keys()) == {"route"}
        assert routes["count"] == len(routes["groups"]["route"])

        # 6. read_codemap supports section selection.
        sig_sec = tools.read_codemap(section="signatures")
        assert "## Signatures" in sig_sec["content"]

        # 7. Compaction removes redundant root symbol on traversal and redundant path on entries.
        callees_raw = tools.get_callees("symbol:app.py#run", depth=1)
        callees_comp = _compact_tool_result(callees_raw, tool_name="get_callees")
        assert "symbol" not in callees_comp
        assert callees_comp["nodes"][0]["id"] == "symbol:app.py#run"

        entries_comp = _compact_tool_result(tools.list_entries(), tool_name="list_entries")
        assert "path" not in entries_comp["groups"]["cli"][0]

    # 8. grep_search compaction must preserve `path` and `text` (not strip them via _slim_symbol).
    with GrepWorkspaceTools(repo) as grep_tools:
        raw_grep = grep_tools.grep_search(r"def helper", path="util.py")
        comp_grep = _compact_tool_result(raw_grep, tool_name="grep_search")
        assert len(comp_grep["matches"]) == 1
        assert comp_grep["matches"][0]["path"] == "util.py"
        assert "def helper" in comp_grep["matches"][0]["text"]

    # 9. Multi-line read_file truncation updates `end_line` on line boundaries.
    multiline = {
        "path": "big.py",
        "start_line": 1,
        "end_line": 100,
        "total_lines": 100,
        "content": "\n".join(f"line_{i} = {'x' * 60}" for i in range(1, 101)),
    }
    trimmed = _compact_tool_result(multiline, tool_name="read_file", max_chars=1200)
    assert trimmed["truncated"] is True
    assert trimmed["end_line"] < 100
    kept_lines = [ln for ln in trimmed["content"].splitlines() if ln != "... [truncated]"]
    assert trimmed["end_line"] == len(kept_lines)
    assert len(json.dumps(trimmed, ensure_ascii=False)) <= 1200


def test_live_comparison_enforces_accurate_steps_dedup_and_final_synthesis(tmp_path: Path) -> None:
    from eval.models import ModelResponse, ScriptedModelClient, ToolCall
    from eval.runner import run_live_comparison

    repo = _built_python_repo(tmp_path)
    seen_system_prompts: list[str] = []
    seen_tools_per_call: list[int] = []

    def handler(*, system_prompt: str, messages: list[dict], tools: list[dict], call_index: int, **_) -> ModelResponse:
        seen_system_prompts.append(system_prompt)
        seen_tools_per_call.append(len(tools))
        # On final synthesis step, tools=[] is passed -> emit final JSON answer.
        if not tools:
            # Verify deduplication occurred when identical call was repeated on step 2.
            tool_msgs = [m for m in messages if m["role"] == "tool"]
            assert any("cached_from_step" in m["content"] for m in tool_msgs)
            return ModelResponse(
                text=json.dumps(
                    {
                        "symbols": ["symbol:util.py#helper"],
                        "call_chain": [],
                        "signatures": {"symbol:util.py#helper": "def helper(value: int) -> int"},
                        "files": ["util.py"],
                        "explanation": "Synthesized on final step.",
                    }
                ),
                input_tokens=60,
                output_tokens=20,
            )
        if "search_signatures" in {t["name"] for t in tools}:
            return ModelResponse(
                tool_calls=[ToolCall(id=f"c-{call_index}", name="search_signatures", arguments={"path": "util.py"})],
                input_tokens=50,
                output_tokens=10,
            )
        return ModelResponse(
            tool_calls=[ToolCall(id=f"g-{call_index}", name="grep_search", arguments={"pattern": "def helper", "path": "util.py"})],
            input_tokens=50,
            output_tokens=10,
        )

    client = ScriptedModelClient(handler=handler, model_id="openai/gpt-oss-20b")
    res = run_live_comparison(
        repo,
        question="Find helper signature in util.py",
        model_client=client,
        modes=("atlas", "grep_only"),
        max_steps=3,
    )

    assert all("at most 3 steps" in sp for sp in seen_system_prompts)
    assert all("at most 15 steps" not in sp for sp in seen_system_prompts)
    # Step 1 (tools>0), Step 2 (tools>0, duplicate call), Step 3 (tools==0 -> final synthesis)
    assert seen_tools_per_call == [7, 7, 0, 3, 3, 0]
    for mode in ("atlas", "grep_only"):
        mode_res = res["modes"][mode]
        assert mode_res["steps"] == 3
        assert mode_res["error"] is None
        assert mode_res["parsed"] is not None
        assert mode_res["parsed"]["symbols"] == ["symbol:util.py#helper"]
        assert "response_chars" in mode_res["tool_calls"][0]
        assert len(mode_res["step_usage"]) == 3


def test_token_optimizations_compaction_scope_siblings_and_wire_formatting(tmp_path: Path) -> None:
    from eval.models import ModelResponse, OpenAIModelClient, ScriptedModelClient, ToolCall
    from eval.runner import _compact_tool_result, _format_atlas_tool_for_llm, run_live_comparison
    from eval.tools import AtlasWorkspaceTools

    # 1. Groq/OpenAI usage details capture reasoning_tokens and cached_tokens.
    def fake_oai(url: str, headers: dict, payload: dict) -> dict:
        return {
            "choices": [{"message": {"content": '{"symbols":[]}'}, "finish_reason": "stop"}],
            "usage": {
                "prompt_tokens": 120,
                "completion_tokens": 45,
                "completion_tokens_details": {"reasoning_tokens": 30},
                "prompt_tokens_details": {"cached_tokens": 60},
            },
        }

    oai = OpenAIModelClient("openai/gpt-oss-20b", api_key="test-key", transport=fake_oai)
    oai_resp = oai.generate(system_prompt="s", messages=[{"role": "user", "content": "q"}], tools=[])
    assert oai_resp.input_tokens == 120
    assert oai_resp.output_tokens == 45
    assert oai_resp.reasoning_tokens == 30
    assert oai_resp.cached_tokens == 60

    # 2. _compact_tool_result trims oversized `matches` cleanly without destroying structure.
    many_matches = {
        "query": "item",
        "mode": "substring",
        "count": 20,
        "matches": [
            {
                "id": f"symbol:mod_{i}.py#func_{i}",
                "line": i + 1,
                "end_line": i + 10,
                "signature": f"def func_{i}(alpha: str, beta: int, gamma: float = 1.0) -> dict[str, Any]",
            }
            for i in range(20)
        ],
    }
    comp_matches = _compact_tool_result(many_matches, tool_name="search_signatures", max_chars=900)
    assert comp_matches["truncated"] is True
    assert isinstance(comp_matches["matches"], list)
    assert len(comp_matches["matches"]) >= 1
    assert "preview" not in comp_matches
    assert len(json.dumps(comp_matches, separators=(",", ":"), ensure_ascii=False)) <= 900

    # 3. Scope prioritization, | multi-term query, siblings, and ambiguous candidate signatures.
    repo = tmp_path / "scoped_repo"
    (repo / "backend").mkdir(parents=True)
    (repo / "frontend").mkdir(parents=True)
    (repo / "backend" / "service.py").write_text(
        "def shared_fn(x: int) -> int:\n    return x\n\n"
        "def intake_fn(a: str) -> str:\n    return a\n\n"
        "def jurisdiction_fn(amt: float) -> dict:\n    return {'amt': amt}\n",
        encoding="utf-8",
    )
    (repo / "frontend" / "client.py").write_text(
        "def shared_fn(x: int) -> int:\n    return x + 1\n",
        encoding="utf-8",
    )
    assert run_atlas("build", cwd=repo).returncode == 0

    with AtlasWorkspaceTools(
        repo, scope="backend", compact_schemas=True, include_file_siblings=True
    ) as tools:
        or_hits = tools.search_signatures("intake_fn|jurisdiction_fn")
        or_ids = {m["id"] for m in or_hits["matches"]}
        assert or_ids == {
            "symbol:backend/service.py#intake_fn",
            "symbol:backend/service.py#jurisdiction_fn",
        }

        narrow = tools.search_signatures(query="intake_fn", path="backend/service.py")
        assert len(narrow["matches"]) == 1
        assert len(narrow.get("other_in_file", [])) == 2

        ambig = tools.resolve_symbol("shared_fn")
        assert ambig["found"] is False
        assert ambig["reason"] == "ambiguous"
        assert ambig["candidates"][0]["id"] == "symbol:backend/service.py#shared_fn"
        assert "def shared_fn" in ambig["candidates"][0]["signature"]

        comp_narrow = _compact_tool_result(narrow, tool_name="search_signatures", max_chars=2600)
        wire = _format_atlas_tool_for_llm(comp_narrow, tool_name="search_signatures", max_chars=2600)
        assert "symbol:backend/service.py#intake_fn" in wire
        assert "other_in_file:" in wire
        assert "symbol:backend/service.py#jurisdiction_fn" in wire

    # 4. File-coverage & read-range caching + pre-tool narration stripping in live Atlas loop.
    seen_tool_contents: list[str] = []
    seen_assistant_contents: list[str] = []
    step_idx = 0

    def cache_handler(*, messages: list[dict], tools: list[dict], **_) -> ModelResponse:
        nonlocal step_idx
        step_idx += 1
        for m in messages:
            if m["role"] == "tool":
                seen_tool_contents.append(str(m["content"]))
            elif m["role"] == "assistant":
                seen_assistant_contents.append(str(m.get("content", "")))
        if step_idx == 1:
            return ModelResponse(
                text="Verbose thinking that should not accumulate.",
                tool_calls=[ToolCall(id="t1", name="search_signatures", arguments={"path": "backend/service.py"})],
                input_tokens=40,
                output_tokens=10,
            )
        if step_idx == 2:
            return ModelResponse(
                text="More narration.",
                tool_calls=[
                    ToolCall(
                        id="t2",
                        name="search_signatures",
                        arguments={"query": "intake_fn", "path": "backend/service.py"},
                    )
                ],
                input_tokens=50,
                output_tokens=10,
            )
        return ModelResponse(
            text=json.dumps({
                "symbols": ["symbol:backend/service.py#intake_fn"],
                "call_chain": [],
                "signatures": {"symbol:backend/service.py#intake_fn": "def intake_fn(a: str) -> str"},
                "files": ["backend/service.py"],
                "explanation": "Found via covered file cache.",
            }),
            input_tokens=60,
            output_tokens=15,
        )

    res = run_live_comparison(
        repo,
        question="Find intake_fn in backend/service.py",
        model_client=ScriptedModelClient(handler=cache_handler, model_id="openai/gpt-oss-20b"),
        modes=("atlas",),
        max_steps=4,
        scope="backend",
    )
    assert res["modes"]["atlas"]["steps"] == 3
    assert any("cached_from_step" in c for c in seen_tool_contents)
    assert all(c == "" for c in seen_assistant_contents)

    # 5. Groq/OpenAI flattens tool history when tools=[] and retries on tool_use_failed.
    from eval.models import GroqModelClient

    wire_payloads: list[dict] = []

    def flaky_groq(url: str, headers: dict, payload: dict) -> dict:
        wire_payloads.append(payload)
        if len(wire_payloads) == 1:
            raise RuntimeError(
                'HTTP 400 from https://api.groq.com/openai/v1/chat/completions: '
                '{"error":{"message":"Tool choice is none, but model called a tool","code":"tool_use_failed"}}'
            )
        return {
            "choices": [{"message": {"content": '{"symbols":[]}'}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 90, "completion_tokens": 12},
        }

    g_client = GroqModelClient("openai/gpt-oss-20b", api_key="test-key", transport=flaky_groq)
    g_resp = g_client.generate(
        system_prompt="sys",
        messages=[
            {"role": "user", "content": "q"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"id": "c1", "name": "grep_search", "arguments": {"pattern": "foo"}}],
            },
            {"role": "tool", "tool_call_id": "c1", "name": "grep_search", "content": '{"matches":[]}'},
            {"role": "user", "content": "Final step: answer now."},
        ],
        tools=[],
    )
    assert g_resp.text == '{"symbols":[]}'
    assert len(wire_payloads) == 2
    assert wire_payloads[1].get("response_format") == {"type": "json_object"}
    assert all(m.get("role") != "tool" and "tool_calls" not in m for m in wire_payloads[0]["messages"])
    assert any("[Tool grep_search(" in str(m.get("content")) for m in wire_payloads[0]["messages"])


def test_advanced_search_wire_dedup_and_bug_fixes(tmp_path: Path) -> None:
    from eval.models import ModelResponse, ScriptedModelClient, ToolCall
    from eval.runner import _compact_tool_result, _format_atlas_tool_for_llm, run_live_comparison
    from eval.tools import AtlasWorkspaceTools

    repo = tmp_path / "adv_repo"
    (repo / "app" / "routers").mkdir(parents=True)
    (repo / "app" / "routers" / "auth.py").write_text(
        "def helper_auth_flag(x: bool) -> bool:\n    return x\n\n"
        "def login_user(email: str) -> str:\n    return verify_token(email)\n\n"
        "def verify_token(token: str) -> str:\n    return token\n\n"
        "def register_user(email: str) -> str:\n    return email\n\n"
        "def logout_user() -> None:\n    pass\n",
        encoding="utf-8",
    )
    assert run_atlas("build", cwd=repo).returncode == 0

    with AtlasWorkspaceTools(repo, compact_schemas=True, include_file_siblings=True) as tools:
        # 1. Keyword search does not short-circuit on a single incidental signature hit.
        auth_hits = tools.search_signatures("auth")
        auth_ids = {m["id"] for m in auth_hits["matches"]}
        assert "symbol:app/routers/auth.py#helper_auth_flag" in auth_ids
        assert "symbol:app/routers/auth.py#login_user" in auth_ids
        assert "symbol:app/routers/auth.py#register_user" in auth_ids

        # 2. Comma-separated multi-symbol query works without requiring '|'.
        comma_hits = tools.search_signatures("login_user, register_user")
        assert {m["id"] for m in comma_hits["matches"]} == {
            "symbol:app/routers/auth.py#login_user",
            "symbol:app/routers/auth.py#register_user",
        }

        # 3. <path>#<name> without `symbol:` prefix resolves in resolve_symbol / get_callees.
        callees = tools.get_callees("app/routers/auth.py#login_user", depth=1)
        assert callees["found"] is True
        assert {n["id"] for n in callees["nodes"]} == {
            "symbol:app/routers/auth.py#login_user",
            "symbol:app/routers/auth.py#verify_token",
        }
        comp_callees = _compact_tool_result(callees, tool_name="get_callees")
        assert comp_callees["truncated"] is False

        # 4. read_file supports line_start/line_end aliases.
        rf = tools.read_file("app/routers/auth.py", line_start=4, line_end=5)
        assert rf["start_line"] == 4
        assert rf["end_line"] == 5
        assert "def login_user" in rf["content"]

        # 5. Single-file wire format groups >=4 symbols with id_prefix and complete footer.
        file_sigs = tools.search_signatures(path="app/routers/auth.py")
        wire_file = _format_atlas_tool_for_llm(
            _compact_tool_result(file_sigs, tool_name="search_signatures"),
            tool_name="search_signatures",
            max_chars=2600,
        )
        assert "[id_prefix=symbol:app/routers/auth.py#]" in wire_file
        assert "#login_user" in wire_file
        assert "[complete file symbols;" in wire_file

    # 6. Multiline read_file wire formatting preserves content lines under tight wire_cap.
    multiline = {
        "path": "app/routers/auth.py",
        "start_line": 1,
        "end_line": 40,
        "total_lines": 40,
        "content": "\n".join(f"line_{i} = {'x' * 50}" for i in range(1, 41)),
    }
    wire_read = _format_atlas_tool_for_llm(multiline, tool_name="read_file", max_chars=900)
    assert "line_1 =" in wire_read
    assert len(wire_read) <= 900

    # 7. Cross-step deduplication: covered_sig_paths via siblings, partial read_file overlap, and sig_ref.
    final_tool_outputs: list[str] = []
    step_num = 0

    def dedup_handler(*, messages: list[dict], tools: list[dict], **_) -> ModelResponse:
        nonlocal step_num
        step_num += 1
        if not tools:
            final_tool_outputs.extend(str(m["content"]) for m in messages if m["role"] == "tool")
            return ModelResponse(
                text=json.dumps({
                    "symbols": ["symbol:app/routers/auth.py#login_user"],
                    "call_chain": [],
                    "signatures": {"symbol:app/routers/auth.py#login_user": "def login_user(email: str) -> str"},
                    "files": ["app/routers/auth.py"],
                    "explanation": "Done.",
                }),
                input_tokens=100,
                output_tokens=20,
            )
        if step_num == 1:
            return ModelResponse(
                tool_calls=[
                    ToolCall(id="s1", name="search_signatures", arguments={"path": "app/routers/auth.py", "query": "login_user"})
                ],
                input_tokens=50,
                output_tokens=10,
            )
        if step_num == 2:
            return ModelResponse(
                tool_calls=[
                    ToolCall(id="s2", name="search_signatures", arguments={"path": "app/routers/auth.py", "query": "register_user"})
                ],
                input_tokens=60,
                output_tokens=10,
            )
        if step_num == 3:
            return ModelResponse(
                tool_calls=[
                    ToolCall(id="s3", name="get_callees", arguments={"symbol": "app/routers/auth.py#login_user", "depth": 1})
                ],
                input_tokens=70,
                output_tokens=10,
            )
        if step_num == 4:
            return ModelResponse(
                tool_calls=[
                    ToolCall(id="s4", name="read_file", arguments={"path": "app/routers/auth.py", "start_line": 1, "end_line": 5})
                ],
                input_tokens=80,
                output_tokens=10,
            )
        return ModelResponse(
            tool_calls=[
                ToolCall(id="s5", name="read_file", arguments={"path": "app/routers/auth.py", "start_line": 1, "end_line": 10})
            ],
            input_tokens=90,
            output_tokens=10,
        )

    run_res = run_live_comparison(
        repo,
        question="Trace login_user",
        model_client=ScriptedModelClient(handler=dedup_handler, model_id="openai/gpt-oss-20b"),
        modes=("atlas",),
        max_steps=6,
    )
    assert run_res["modes"]["atlas"]["error"] is None
    assert len(final_tool_outputs) == 5
    # Step 2 covered by Step 1 siblings cache.
    assert "cached_from_step" in final_tool_outputs[1]
    # Step 3 get_callees reuses Step 1 signatures via @1.
    assert "(sig @1)" in final_tool_outputs[2]
    # Step 5 overlapping read_file slices off lines 1-5 and starts at L6.
    assert "app/routers/auth.py L6-" in final_tool_outputs[4]

    # 8. Groq pseudo-tool 'JSON' rejection when tools are still active recovers cleanly without tools.
    from eval.models import GroqModelClient

    pseudo_payloads: list[dict] = []

    def pseudo_json_groq(url: str, headers: dict, payload: dict) -> dict:
        pseudo_payloads.append(payload)
        if len(pseudo_payloads) == 1:
            raise RuntimeError(
                'HTTP 400 from https://api.groq.com/openai/v1/chat/completions: '
                '{"error":{"message":"attempted to call tool \'JSON\' which was not in request.tools",'
                '"code":"tool_use_failed","failed_generation":"{\\"name\\": \\"JSON\\", \\"arguments\\": {\\"symbols\\": []}}"}}'
            )
        return {
            "choices": [{"message": {"content": '{"symbols":[],"call_chain":[],"signatures":{},"files":[],"explanation":"ok"}'}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 110, "completion_tokens": 20},
        }

    p_client = GroqModelClient("openai/gpt-oss-20b", api_key="test-key", transport=pseudo_json_groq)
    p_resp = p_client.generate(
        system_prompt="sys",
        messages=[{"role": "user", "content": "q"}],
        tools=[{"name": "search_signatures", "description": "search", "inputSchema": {"type": "object", "properties": {}}}],
    )
    assert '"symbols":[]' in p_resp.text
    assert "tools" not in pseudo_payloads[1]
    assert pseudo_payloads[1].get("response_format") == {"type": "json_object"}

    # 9. Scoped read_codemap returns only files matching scope, and scoped search_signatures filters out-of-scope noise.
    (repo / "frontend").mkdir(parents=True, exist_ok=True)
    (repo / "frontend" / "client.py").write_text("def login_user() -> None:\n    pass\n", encoding="utf-8")
    assert run_atlas("build", cwd=repo).returncode == 0
    with AtlasWorkspaceTools(repo, scope="app/routers", compact_schemas=True, include_file_siblings=True) as scoped_tools:
        scoped_cm = scoped_tools.read_codemap()
        assert "app/routers/auth.py" in scoped_cm["content"]
        assert "frontend/client.py" not in scoped_cm["content"]
        scoped_search = scoped_tools.search_signatures("login_user")
        assert all(m["path"].startswith("app/routers") for m in scoped_search["matches"])


def test_provider_token_accounting_and_run_isolation_regression(tmp_path: Path) -> None:
    from eval.models import AnthropicModelClient, GeminiModelClient, GroqModelClient
    from eval.runner import run_live_comparison

    # 1. Gemini extracts thoughtsTokenCount, cachedContentTokenCount, toolUsePromptTokenCount, and totalTokenCount.
    def fake_gemini_usage(url: str, headers: dict, payload: dict) -> dict:
        return {
            "candidates": [{"content": {"parts": [{"text": '{"symbols":[],"call_chain":[],"signatures":{},"files":[],"explanation":"ok"}'}]}, "finishReason": "STOP"}],
            "usageMetadata": {
                "promptTokenCount": 1000,
                "cachedContentTokenCount": 400,
                "candidatesTokenCount": 80,
                "thoughtsTokenCount": 250,
                "toolUsePromptTokenCount": 50,
                "totalTokenCount": 1380,
            },
        }

    gem = GeminiModelClient("gemini-4-hydrogen", api_key="test-gem", transport=fake_gemini_usage)
    gem_resp = gem.generate(system_prompt="sys", messages=[{"role": "user", "content": "q"}], tools=[])
    assert gem_resp.input_tokens == 1050
    assert gem_resp.output_tokens == 80
    assert gem_resp.reasoning_tokens == 250
    assert gem_resp.cached_tokens == 400
    assert gem_resp.tool_input_tokens == 50
    assert gem_resp.total_tokens == 1380
    assert gem_resp.api_requests == 1
    assert gem_resp.usage_source == "actual"

    # 2. Anthropic sums uncached + cache_creation + cache_read into input_tokens and tracks cached_tokens.
    def fake_anthropic_cache(url: str, headers: dict, payload: dict) -> dict:
        return {
            "content": [{"type": "text", "text": '{"symbols":[]}'}],
            "usage": {
                "input_tokens": 120,
                "cache_creation_input_tokens": 300,
                "cache_read_input_tokens": 500,
                "output_tokens": 40,
            },
            "stop_reason": "end_turn",
        }

    ant = AnthropicModelClient("claude-sonnet-4-20250514", api_key="test-ant", transport=fake_anthropic_cache)
    ant_resp = ant.generate(system_prompt="sys", messages=[{"role": "user", "content": "q"}], tools=[])
    assert ant_resp.input_tokens == 920
    assert ant_resp.cached_tokens == 500
    assert ant_resp.output_tokens == 40
    assert ant_resp.total_tokens == 960
    assert ant_resp.usage_source == "actual"

    # 3. Missing usage metadata falls back to estimated usage and marks usage_source="estimated".
    gem_no_usage = GeminiModelClient(
        "gemini-4-hydrogen",
        api_key="test-gem",
        transport=lambda u, h, p: {"candidates": [{"content": {"parts": [{"text": "ok"}]}, "finishReason": "STOP"}]},
    )
    est_resp = gem_no_usage.generate(system_prompt="sys", messages=[{"role": "user", "content": "hello"}], tools=[])
    assert est_resp.usage_source == "estimated"
    assert est_resp.input_tokens > 0
    assert est_resp.output_tokens > 0

    # 4. Groq retry counts api_requests=2 without double-counting tokens.
    retry_attempts = 0

    def fake_groq_retry(url: str, headers: dict, payload: dict) -> dict:
        nonlocal retry_attempts
        retry_attempts += 1
        if retry_attempts == 1:
            raise RuntimeError('HTTP 400: {"error":{"code":"tool_use_failed","message":"Tool choice is none"}}')
        return {
            "choices": [{"message": {"content": '{"symbols":[],"call_chain":[],"signatures":{},"files":[],"explanation":"ok"}'}, "finish_reason": "stop"}],
            "usage": {
                "prompt_tokens": 200,
                "completion_tokens": 60,
                "total_tokens": 260,
                "completion_tokens_details": {"reasoning_tokens": 25},
                "prompt_tokens_details": {"cached_tokens": 100},
            },
        }

    groq = GroqModelClient("openai/gpt-oss-120b", api_key="gsk_test", transport=fake_groq_retry)
    groq_resp = groq.generate(system_prompt="sys", messages=[{"role": "user", "content": "q"}], tools=[])
    assert groq_resp.api_requests == 2
    assert groq_resp.total_tokens == 260
    assert groq_resp.reasoning_tokens == 25
    assert groq_resp.cached_tokens == 100

    # 5. Regression scenarios 1-4 & 6: order independence, consecutive runs, model switch, sequential questions.
    repo = _built_python_repo(tmp_path)
    recorded_payloads: list[tuple[str, list[dict[str, Any]]]] = []

    def make_recording_transport(provider_kind: str):
        def _transport(url: str, headers: dict, payload: dict) -> dict:
            if provider_kind == "gemini":
                msgs = payload.get("contents", [])
                recorded_payloads.append(("gemini", msgs))
                has_fn = any(isinstance(p, dict) and "functionResponse" in p for m in msgs for p in m.get("parts", []))
                has_atlas = any(
                    d.get("name") == "list_entries"
                    for t in payload.get("tools", [])
                    for d in t.get("functionDeclarations", [])
                )
                if not has_fn:
                    call_name = "list_entries" if has_atlas else "list_files"
                    return {
                        "candidates": [{"content": {"parts": [{"functionCall": {"name": call_name, "args": {}}}]}, "finishReason": "STOP"}],
                        "usageMetadata": {
                            "promptTokenCount": 500 if has_atlas else 450,
                            "candidatesTokenCount": 20,
                            "thoughtsTokenCount": 100,
                            "cachedContentTokenCount": 50,
                            "totalTokenCount": 620 if has_atlas else 570,
                        },
                    }
                return {
                    "candidates": [{"content": {"parts": [{"text": '{"symbols":["symbol:app.py#run"],"call_chain":[],"signatures":{},"files":["app.py"],"explanation":"ok"}'}]}, "finishReason": "STOP"}],
                    "usageMetadata": {
                        "promptTokenCount": 700 if has_atlas else 650,
                        "candidatesTokenCount": 30,
                        "thoughtsTokenCount": 120,
                        "cachedContentTokenCount": 80,
                        "totalTokenCount": 850 if has_atlas else 800,
                    },
                }
            msgs = payload.get("messages", [])
            recorded_payloads.append(("groq", msgs))
            has_tool = any(m.get("role") == "tool" for m in msgs)
            has_atlas = any(
                (t.get("function") or {}).get("name") == "list_entries"
                for t in payload.get("tools", [])
            )
            if not has_tool:
                call_name = "list_entries" if has_atlas else "list_files"
                return {
                    "choices": [{"message": {"content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": call_name, "arguments": "{}"}}]}, "finish_reason": "tool_calls"}],
                    "usage": {
                        "prompt_tokens": 300 if has_atlas else 280,
                        "completion_tokens": 40,
                        "total_tokens": 340 if has_atlas else 320,
                        "completion_tokens_details": {"reasoning_tokens": 15},
                        "prompt_tokens_details": {"cached_tokens": 0},
                    },
                }
            return {
                "choices": [{"message": {"content": '{"symbols":["symbol:app.py#run"],"call_chain":[],"signatures":{},"files":["app.py"],"explanation":"ok"}'}, "finish_reason": "stop"}],
                "usage": {
                    "prompt_tokens": 420 if has_atlas else 400,
                    "completion_tokens": 50,
                    "total_tokens": 470 if has_atlas else 450,
                    "completion_tokens_details": {"reasoning_tokens": 20},
                    "prompt_tokens_details": {"cached_tokens": 100},
                },
            }
        return _transport

    gem_client = GeminiModelClient("gemini-4-hydrogen", api_key="test-gem", transport=make_recording_transport("gemini"))
    groq_client = GroqModelClient("openai/gpt-oss-120b", api_key="gsk_test", transport=make_recording_transport("groq"))

    # Scenario 1 & 2: Atlas then Grep vs Grep then Atlas
    run_ag = run_live_comparison(repo, question="Question One: find run", model_client=gem_client, modes=("atlas", "grep_only"), max_steps=4)
    run_ga = run_live_comparison(repo, question="Question One: find run", model_client=gem_client, modes=("grep_only", "atlas"), max_steps=4)
    assert run_ag["isolated_context"] is True
    assert run_ag["usage_source"] == "actual"
    assert run_ag["modes"]["atlas"]["total_tokens"] == run_ga["modes"]["atlas"]["total_tokens"] == 1470
    assert run_ag["modes"]["grep_only"]["total_tokens"] == run_ga["modes"]["grep_only"]["total_tokens"] == 1370
    assert run_ag["modes"]["atlas"]["reasoning_tokens"] == 220
    assert run_ag["modes"]["atlas"]["cached_tokens"] == 130
    assert run_ag["deltas"]["total_tokens"] == 100
    assert run_ag["deltas"]["total_tokens_pct"] == pytest.approx(7.3)
    assert run_ag["modes"]["atlas"]["run_id"] != run_ga["modes"]["atlas"]["run_id"]

    # Scenario 3 & 4 & 6: Run twice consecutively, switch to GPT-OSS-120B, run second question.
    recorded_payloads.clear()
    run_q1 = run_live_comparison(repo, question="Question Alpha", model_client=groq_client, modes=("atlas", "grep_only"), max_steps=4)
    run_q2 = run_live_comparison(repo, question="Question Beta", model_client=groq_client, modes=("atlas", "grep_only"), max_steps=4)
    assert run_q1["modes"]["atlas"]["total_tokens"] == run_q2["modes"]["atlas"]["total_tokens"] == 810
    assert run_q1["modes"]["grep_only"]["total_tokens"] == run_q2["modes"]["grep_only"]["total_tokens"] == 770
    # Verify Question Beta API payloads contain ONLY Question Beta (never Question Alpha).
    q2_payloads = recorded_payloads[4:]
    assert len(q2_payloads) == 4
    for _, msgs in q2_payloads:
        serialized = json.dumps(msgs)
        assert "Question Alpha" not in serialized
        assert "Question Beta" in serialized
        assert "Question One" not in serialized


def test_groq_output_parse_failed_and_incomplete_response_recovery(tmp_path: Path) -> None:
    from eval.models import GeminiModelClient, GroqModelClient, ModelResponse, ScriptedModelClient, ToolCall
    from eval.runner import run_live_comparison

    repo = _built_python_repo(tmp_path)

    # 1. Groq output_parse_failed with tools active + response_format fallback preserves tool history and bounds retries.
    seen_payloads: list[dict[str, Any]] = []
    call_counter = 0

    def groq_parse_recovery_transport(url: str, headers: dict, payload: dict) -> dict:
        nonlocal call_counter
        call_counter += 1
        seen_payloads.append(payload)
        # Step 1: initial tool lookup succeeds.
        if call_counter == 1:
            return {
                "choices": [{
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {"id": "tc1", "type": "function", "function": {"name": "search_signatures", "arguments": '{"path":"util.py"}'}}
                        ],
                    },
                    "finish_reason": "tool_calls",
                }],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
            }
        # Step 2, attempt 1: Groq Harmony parser fails with output_parse_failed mid-loop.
        if call_counter == 2:
            raise RuntimeError(
                'HTTP 400 from https://api.groq.com/openai/v1/chat/completions: '
                '{"error":{"message":"Parsing failed. The model generated output that could not be parsed.","type":"invalid_request_error","code":"output_parse_failed"}}'
            )
        # Step 2, attempt 2: retry preserves prior tool results and invokes second tool call (multi-file dependency).
        if call_counter == 3:
            assert any(m.get("role") == "tool" and "helper" in str(m.get("content")) for m in payload["messages"])
            return {
                "choices": [{
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {"id": "tc2", "type": "function", "function": {"name": "get_callers", "arguments": '{"symbol":"symbol:util.py#helper","depth":1}'}}
                        ],
                    },
                    "finish_reason": "tool_calls",
                }],
                "usage": {"prompt_tokens": 140, "completion_tokens": 25, "total_tokens": 165},
            }
        # Step 3, attempt 1 (final step or synthesis): output_parse_failed when tools=[] -> retries with json_object.
        if call_counter == 4:
            raise RuntimeError(
                'HTTP 400 from https://api.groq.com/openai/v1/chat/completions: '
                '{"error":{"message":"Parsing failed. The model generated output that could not be parsed.","type":"invalid_request_error","code":"output_parse_failed"}}'
            )
        # Step 3, attempt 2 (with json_object): json_validate_failed -> attempt 3 drops response_format.
        if call_counter == 5:
            assert payload.get("response_format") == {"type": "json_object"}
            raise RuntimeError(
                'HTTP 400 from https://api.groq.com/openai/v1/chat/completions: '
                '{"error":{"message":"Parsing failed.","type":"invalid_request_error","code":"output_parse_failed"}}'
            )
        # Step 3, attempt 3: response_format removed, all retrieved tool evidence preserved.
        assert "response_format" not in payload
        assert "tools" not in payload
        flat_text = json.dumps(payload["messages"])
        assert "util.py" in flat_text and "helper" in flat_text
        return {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "symbols": ["symbol:util.py#helper", "symbol:app.py#add"],
                        "call_chain": ["symbol:app.py#add", "symbol:util.py#helper"],
                        "signatures": {"symbol:util.py#helper": "def helper(value: int) -> int"},
                        "files": ["util.py", "app.py"],
                        "explanation": "Resolved helper and add; build_case_assessment does not exist in this repo (unresolved).",
                    })
                },
                "finish_reason": "stop",
            }],
            "usage": {"prompt_tokens": 200, "completion_tokens": 55, "total_tokens": 255},
        }

    groq_client = GroqModelClient("openai/gpt-oss-120b", api_key="gsk_test", transport=groq_parse_recovery_transport)
    res = run_live_comparison(
        repo,
        question="Return signatures of helper, add callers, and build_case_assessment.",
        model_client=groq_client,
        modes=("atlas",),
        max_steps=3,
    )
    atlas_res = res["modes"]["atlas"]
    assert atlas_res["error"] is None
    assert atlas_res["parsed"] is not None
    assert "symbol:util.py#helper" in atlas_res["parsed"]["signatures"]
    assert "build_case_assessment" in atlas_res["parsed"]["explanation"]
    assert atlas_res["api_requests"] == 6  # step1(1) + step2(2) + step3(3)
    # Verify exact non-double-counted tokens: 120 + 165 + 255 = 540
    assert atlas_res["total_tokens"] == 540
    assert atlas_res["tool_calls_count"] == 2

    # 2. Bounded retries: persistent output_parse_failed stops after max 3 attempts with clear error.
    infinite_fail_calls = 0

    def always_parse_fail(url: str, headers: dict, payload: dict) -> dict:
        nonlocal infinite_fail_calls
        infinite_fail_calls += 1
        raise RuntimeError(
            'HTTP 400 from https://api.groq.com/openai/v1/chat/completions: '
            '{"error":{"message":"Parsing failed. The model generated output that could not be parsed.","type":"invalid_request_error","code":"output_parse_failed"}}'
        )

    bounded_client = GroqModelClient("openai/gpt-oss-120b", api_key="gsk_test", transport=always_parse_fail)
    with pytest.raises(RuntimeError, match="3 attempt\\(s\\).*output_parse_failed"):
        bounded_client.generate(system_prompt="sys", messages=[{"role": "user", "content": "q"}], tools=[])
    assert infinite_fail_calls == 3

    # 3. Intermediate natural-language reasoning mid-loop is rejected and triggers tool/JSON recovery without discarding state.
    loop_step = 0

    def reasoning_then_tool_then_json(*, messages: list[dict], tools: list[dict], **_) -> ModelResponse:
        nonlocal loop_step
        loop_step += 1
        if loop_step == 1:
            # Emits intermediate prose instead of calling tools or emitting valid JSON.
            return ModelResponse(
                text="Let me check helper first and then look for build_case_assessment...",
                tool_calls=[],
                input_tokens=40,
                output_tokens=15,
            )
        if loop_step == 2:
            assert any("intermediate or invalid output" in str(m.get("content", "")) for m in messages)
            return ModelResponse(
                tool_calls=[ToolCall(id="r1", name="resolve_symbol", arguments={"query": "symbol:util.py#helper"})],
                input_tokens=60,
                output_tokens=12,
            )
        if loop_step == 3:
            # Check nonexistent symbol returns not-found without inventing signature.
            return ModelResponse(
                tool_calls=[ToolCall(id="r2", name="resolve_symbol", arguments={"query": "build_case_assessment"})],
                input_tokens=80,
                output_tokens=12,
            )
        assert any("not_found" in str(m.get("content", "")) or '"found":false' in str(m.get("content", "")) or "not" in str(m.get("content", "")) for m in messages if m["role"] == "tool")
        return ModelResponse(
            text=json.dumps({
                "symbols": ["symbol:util.py#helper"],
                "call_chain": [],
                "signatures": {"symbol:util.py#helper": "def helper(value: int) -> int"},
                "files": ["util.py"],
                "explanation": "Resolved helper; build_case_assessment was not found in the repository (unresolved).",
            }),
            input_tokens=100,
            output_tokens=30,
        )

    recovery_res = run_live_comparison(
        repo,
        question="Find helper and build_case_assessment",
        model_client=ScriptedModelClient(handler=reasoning_then_tool_then_json, model_id="openai/gpt-oss-120b"),
        modes=("atlas",),
        max_steps=5,
    )
    assert recovery_res["modes"]["atlas"]["error"] is None
    assert recovery_res["modes"]["atlas"]["parsed"]["signatures"] == {
        "symbol:util.py#helper": "def helper(value: int) -> int"
    }

    # 4. Schema validation is NEVER weakened: missing required fields or truncated JSON at max_steps fails cleanly.
    bad_final_res = run_live_comparison(
        repo,
        question="Find helper",
        model_client=ScriptedModelClient(
            [ModelResponse(text='{"symbols":["symbol:util.py#helper"]}', stop_reason="length", input_tokens=20, output_tokens=10)],
            model_id="openai/gpt-oss-120b",
        ),
        modes=("atlas",),
        max_steps=1,
    )
    assert bad_final_res["modes"]["atlas"]["parsed"] is None
    assert bad_final_res["modes"]["atlas"]["error"] is not None
    assert "Missing required JSON fields" in bad_final_res["modes"]["atlas"]["error"]

    # 5. Gemini provider continues working cleanly alongside Groq fixes.
    gem_ok = GeminiModelClient(
        "gemini-4-hydrogen",
        api_key="gem-key",
        transport=lambda u, h, p: {
            "candidates": [{"content": {"parts": [{"text": json.dumps({"symbols": ["symbol:util.py#helper"], "call_chain": [], "signatures": {"symbol:util.py#helper": "def helper(value: int) -> int"}, "files": ["util.py"], "explanation": "ok"})}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 20, "thoughtsTokenCount": 10, "totalTokenCount": 80},
        },
    )
    gem_res = run_live_comparison(repo, question="Find helper", model_client=gem_ok, modes=("atlas",), max_steps=3)
    assert gem_res["modes"]["atlas"]["error"] is None
    assert gem_res["modes"]["atlas"]["total_tokens"] == 80












