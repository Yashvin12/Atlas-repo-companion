"""API and security tests for the local Atlas Workbench (`atlas.ui`)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from atlas.ui.app import create_app
from tests.support import copy_fixture


def test_ui_unbuilt_repo_and_build_flow(tmp_path: Path) -> None:
    repo = copy_fixture(tmp_path, "python_repo")
    client = TestClient(create_app(repo), base_url="http://127.0.0.1:8420")

    unbuilt = client.get("/api/overview")
    assert unbuilt.status_code == 200
    data = unbuilt.json()
    assert data["built"] is False
    assert data["check"]["ok"] is False

    built = client.post("/api/build")
    assert built.status_code == 200
    assert built.json()["ok"] is True

    overview = client.get("/api/overview").json()
    assert overview["built"] is True
    assert overview["counts"]["files_total"] == 2
    assert overview["counts"]["symbols_total"] == 12
    assert overview["counts"]["entries_total"] == 4
    assert overview["check"]["ok"] is True


def test_ui_serve_queries_files_source_and_security_guards(tmp_path: Path) -> None:
    repo = copy_fixture(tmp_path, "python_repo")
    client = TestClient(create_app(repo), base_url="http://127.0.0.1:8420")
    assert client.post("/api/build").status_code == 200

    # Files & detail
    files = client.get("/api/files").json()
    assert files["count"] == 2
    assert any(f["entry_count"] > 0 for f in files["files"])
    detail = client.get("/api/file", params={"path": "app.py"}).json()
    assert len(detail["symbols"]) == 8
    assert len(detail["entries"]) > 0
    assert detail["data_flow"]

    # Import graph
    imports = client.get("/api/graph/imports").json()
    assert imports["prefix"] == ""
    assert any(edge["to"] == "file:util.py" for edge in imports["edges"])

    # Serve endpoints + RPC envelope
    entries = client.get("/api/serve/entries", params={"include_rpc": "true"}).json()
    assert entries["data"]["count"] == 4
    assert entries["rpc"]["request"]["method"] == "tools/call"

    neighborhood = client.get(
        "/api/serve/neighborhood",
        params={"symbol": "symbol:app.py#run", "direction": "both", "depth": 2},
    ).json()
    assert neighborhood["found"] is True
    node_ids = {n["id"] for n in neighborhood["nodes"]}
    assert "symbol:app.py#main" in node_ids
    assert "symbol:util.py#helper" in node_ids

    # Safe source slice
    src = client.get(
        "/api/source", params={"path": "util.py", "start": 4, "end": 5}
    ).json()
    assert "def helper" in src["content"]

    # Security: block .atlas/, .git/, and path traversal
    for forbidden in (".atlas/graph.json", "../outside.py", "/etc/passwd"):
        resp = client.get("/api/source", params={"path": forbidden})
        assert resp.status_code == 403

    # Security: block non-localhost Host header
    rebinding = client.get("/api/overview", headers={"Host": "evil.example.com"})
    assert rebinding.status_code == 403


def test_ui_check_slim_and_export_endpoints(tmp_path: Path) -> None:
    repo = copy_fixture(tmp_path, "python_repo")
    (repo / "AGENTS.md").write_text(
        "# Instructions\n\n## Architecture\n\nKeep code graph deterministic.\n",
        encoding="utf-8",
    )
    client = TestClient(create_app(repo), base_url="http://127.0.0.1:8420")
    assert client.post("/api/build").status_code == 200

    preview = client.post(
        "/api/slim/preview",
        json={"input_path": "AGENTS.md", "no_llm": True, "max_cost_usd": 1.0},
    ).json()
    assert preview["within_budget"] is True
    assert preview["within_max_cost"] is True
    assert len(preview["relocated_blocks"]) == 1

    applied = client.post(
        "/api/slim/apply",
        json={"input_path": "AGENTS.md", "no_llm": True, "max_cost_usd": 1.0},
    ).json()
    assert applied["relocated"] == ["architecture"]
    assert applied["llm_used"] is False

    agents = client.get("/api/agents").json()
    assert agents["within_budget"] is True
    assert len(agents["skills"]) == 1
    assert agents["skills"][0]["has_trigger"] is True
    assert "## Architecture" in agents["skills"][0]["content"]

    exported = client.post("/api/export").json()
    assert exported["ok"] is True
    assert "manifest.json" in exported["files"]

    status = client.get("/api/export/status").json()
    assert status["exists"] is True
    assert status["valid_manifest"] is True
    assert status["matches_graph_hash"] is True
    assert status["verified_files"]
    assert all(f["verified"] is True and f["size_bytes"] > 0 for f in status["verified_files"])

    viewer = client.get("/api/export/viewer")
    assert viewer.status_code == 200
    assert "Atlas Bundle" in viewer.text


def test_ui_eval_endpoint_reports_frozen_suite(tmp_path: Path) -> None:
    repo = copy_fixture(tmp_path, "python_repo")
    client = TestClient(create_app(repo), base_url="http://127.0.0.1:8420")

    resp = client.get("/api/eval")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["available"] is True
    assert payload["freeze"]["ok"] is True
    assert payload["freeze"]["status"] == "frozen"
    assert payload["summary"]["total_tasks"] == 30
    assert set(payload["repos"].keys()) == {"typer", "zod", "hono"}


def test_ui_serves_built_spa_and_rejects_llm_without_key(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    repo = copy_fixture(tmp_path, "python_repo")
    (repo / "AGENTS.md").write_text(
        "# Instructions\n\n## Architecture\n\nKeep code graph deterministic.\n",
        encoding="utf-8",
    )
    client = TestClient(create_app(repo), base_url="http://127.0.0.1:8420")

    home = client.get("/")
    assert home.status_code == 200
    assert "<!doctype html>" in home.text.lower()

    denied = client.post(
        "/api/slim/apply",
        json={"input_path": "AGENTS.md", "no_llm": False, "max_cost_usd": 1.0},
    )
    assert denied.status_code == 400
    assert "ANTHROPIC_API_KEY" in denied.json()["detail"]


def test_ui_init_agents_enables_export_and_guards_existing(tmp_path: Path) -> None:
    repo = copy_fixture(tmp_path, "python_repo")
    client = TestClient(create_app(repo), base_url="http://127.0.0.1:8420")
    assert client.post("/api/build").status_code == 200

    assert client.get("/api/agents").json()["exists"] is False

    created = client.post("/api/agents/init")
    assert created.status_code == 200
    payload = created.json()
    assert payload["ok"] is True
    assert payload["path"] == "AGENTS.md"
    assert payload["agents"]["exists"] is True
    assert payload["agents"]["within_budget"] is True
    assert all(payload["agents"]["fixed_sections"].values())
    assert (repo / "AGENTS.md").is_file()

    # Refuses to overwrite an existing AGENTS.md
    duplicate = client.post("/api/agents/init")
    assert duplicate.status_code == 409

    # Export works immediately after Lean AGENTS.md initialization
    exported = client.post("/api/export")
    assert exported.status_code == 200
    assert exported.json()["ok"] is True
    assert "AGENTS.md" in exported.json()["files"]


def test_ui_cli_auto_builds_on_startup_unless_no_build(
    tmp_path: Path, monkeypatch
) -> None:
    import uvicorn
    from atlas.ui import main as ui_main

    monkeypatch.setattr(uvicorn, "run", lambda *args, **kwargs: None)

    repo = copy_fixture(tmp_path, "python_repo")
    assert not (repo / ".atlas" / "graph.json").exists()
    assert ui_main(["--no-browser", "--no-build", str(repo)]) == 0
    assert not (repo / ".atlas" / "graph.json").exists()

    assert ui_main(["--no-browser", str(repo)]) == 0
    assert (repo / ".atlas" / "graph.json").is_file()
    assert (repo / "CODEMAP.md").is_file()


def test_ui_eval_reports_gemini_runner_and_runs_live_comparison(
    tmp_path: Path, monkeypatch
) -> None:
    import json
    from eval.models import ModelResponse, ScriptedModelClient, ToolCall

    monkeypatch.setenv("GEMINI_API_KEY", "test-gem-key")
    repo = copy_fixture(tmp_path, "python_repo")
    client = TestClient(create_app(repo), base_url="http://127.0.0.1:8420")
    assert client.post("/api/build").status_code == 200

    eval_meta = client.get("/api/eval").json()
    assert eval_meta["runner"]["default_provider"] == "gemini"
    assert eval_meta["runner"]["gemini_configured"] is True
    assert "gemini-3.8-flash" in eval_meta["runner"]["gemini_models"]
    assert "openai/gpt-oss-20b" in eval_meta["runner"]["groq_models"]
    assert "meta-llama/llama-4-scout-17b-16e-instruct" in eval_meta["runner"]["groq_models"]

    def fake_handler(*, tools, messages, **_kwargs):
        has_tool = any(m["role"] == "tool" for m in messages)
        tool_names = {t["name"] for t in tools}
        if not has_tool:
            if "list_entries" in tool_names:
                return ModelResponse(
                    tool_calls=[ToolCall(id="1", name="list_entries", arguments={})],
                    input_tokens=40,
                    output_tokens=10,
                )
            return ModelResponse(
                tool_calls=[ToolCall(id="2", name="list_files", arguments={})],
                input_tokens=60,
                output_tokens=12,
            )
        return ModelResponse(
            text=json.dumps(
                {
                    "symbols": ["symbol:app.py#run"],
                    "call_chain": [],
                    "signatures": {},
                    "files": ["app.py"],
                    "explanation": "Found run entry.",
                }
            ),
            input_tokens=50,
            output_tokens=15,
        )

    captured_clients: list[tuple[str, str, str | None]] = []

    def fake_factory(provider: str, model_id: str, **kwargs):
        captured_clients.append((provider, model_id, kwargs.get("api_key")))
        return ScriptedModelClient(handler=fake_handler, model_id=model_id)

    monkeypatch.setattr("atlas.ui.app.create_model_client", fake_factory)

    resp = client.post(
        "/api/eval/compare",
        json={
            "question": "Where is run defined?",
            "provider": "gemini",
            "model_id": "gemini-3.8-flash",
            "api_key": "AIza-session-key",
            "modes": "both",
            "max_steps": 6,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert captured_clients == [("gemini", "gemini-3.8-flash", "AIza-session-key")]
    assert data["modes"]["atlas"]["steps"] == 2
    assert data["modes"]["grep_only"]["steps"] == 2
    assert data["deltas"]["total_tokens"] == (40 + 10 + 50 + 15) - (60 + 12 + 50 + 15)
    assert data["modes"]["atlas"]["parsed"]["symbols"] == ["symbol:app.py#run"]

    atlas_only = client.post(
        "/api/eval/compare",
        json={
            "question": "Where is run defined?",
            "provider": "gemini",
            "model_id": "gemini-3.8-flash",
            "api_key": "AIza-session-key",
            "modes": "atlas",
        },
    )
    assert atlas_only.status_code == 200
    atlas_data = atlas_only.json()
    assert set(atlas_data["modes"].keys()) == {"atlas"}
    assert atlas_data["deltas"] is None


def test_ui_eval_compare_isolates_sessions_models_and_repos(
    tmp_path: Path, monkeypatch
) -> None:
    import json
    from eval.models import GeminiModelClient, GroqModelClient

    seen_prompts_by_call: list[dict] = []

    def fake_factory(provider: str, model_id: str, **kwargs):
        if provider == "gemini":
            def gem_transport(url: str, headers: dict, payload: dict) -> dict:
                seen_prompts_by_call.append({"provider": provider, "model": model_id, "contents": payload["contents"]})
                has_fn = any(
                    isinstance(p, dict) and "functionResponse" in p
                    for m in payload["contents"]
                    for p in m.get("parts", [])
                )
                has_atlas = any(
                    d.get("name") == "list_entries"
                    for t in payload.get("tools", [])
                    for d in t.get("functionDeclarations", [])
                )
                if not has_fn:
                    fn = "list_entries" if has_atlas else "list_files"
                    return {
                        "candidates": [{"content": {"parts": [{"functionCall": {"name": fn, "args": {}}}]}, "finishReason": "STOP"}],
                        "usageMetadata": {
                            "promptTokenCount": 100,
                            "candidatesTokenCount": 15,
                            "thoughtsTokenCount": 25,
                            "cachedContentTokenCount": 10,
                            "totalTokenCount": 140,
                        },
                    }
                return {
                    "candidates": [{"content": {"parts": [{"text": '{"symbols":["symbol:app.py#run"],"call_chain":[],"signatures":{},"files":["app.py"],"explanation":"ok"}'}]}, "finishReason": "STOP"}],
                    "usageMetadata": {
                        "promptTokenCount": 150,
                        "candidatesTokenCount": 20,
                        "thoughtsTokenCount": 30,
                        "cachedContentTokenCount": 20,
                        "totalTokenCount": 200,
                    },
                }
            return GeminiModelClient(model_id, api_key=kwargs.get("api_key") or "test-gem", transport=gem_transport)

        def groq_transport(url: str, headers: dict, payload: dict) -> dict:
            seen_prompts_by_call.append({"provider": provider, "model": model_id, "messages": payload["messages"]})
            return {
                "choices": [{"message": {"content": '{"symbols":["symbol:app.py#run"],"call_chain":[],"signatures":{},"files":["app.py"],"explanation":"ok"}'}, "finish_reason": "stop"}],
                "usage": {
                    "prompt_tokens": 90,
                    "completion_tokens": 30,
                    "total_tokens": 120,
                    "completion_tokens_details": {"reasoning_tokens": 10},
                    "prompt_tokens_details": {"cached_tokens": 0},
                },
            }
        return GroqModelClient(model_id, api_key=kwargs.get("api_key") or "gsk_test", transport=groq_transport)

    monkeypatch.setattr("atlas.ui.app.create_model_client", fake_factory)

    # Repo A (existing UI session)
    repo_a = copy_fixture(tmp_path / "a", "python_repo")
    client_existing = TestClient(create_app(repo_a), base_url="http://127.0.0.1:8420")
    assert client_existing.post("/api/build").status_code == 200

    # Run 1: Gemini 4 Hydrogen in existing session
    r1 = client_existing.post(
        "/api/eval/compare",
        json={
            "question": "First question on repo A",
            "provider": "gemini",
            "model_id": "gemini-4-hydrogen",
            "api_key": "AIza-test",
            "modes": "both",
            "max_steps": 4,
        },
    ).json()
    assert r1["isolated_context"] is True
    assert r1["usage_source"] == "actual"
    assert r1["modes"]["atlas"]["reasoning_tokens"] == 55
    assert r1["modes"]["atlas"]["cached_tokens"] == 30
    assert r1["modes"]["atlas"]["total_tokens"] == 340
    assert r1["deltas"]["total_tokens"] == 0
    assert r1["deltas"]["total_tokens_pct"] == 0.0

    # Run 2: Switch to GPT-OSS-120B in same existing session
    r2 = client_existing.post(
        "/api/eval/compare",
        json={
            "question": "Second question on repo A",
            "provider": "groq",
            "model_id": "openai/gpt-oss-120b",
            "api_key": "gsk_test",
            "modes": "both",
            "max_steps": 4,
        },
    ).json()
    assert r2["modes"]["atlas"]["total_tokens"] == 120
    assert r2["modes"]["atlas"]["reasoning_tokens"] == 10
    assert all("First question" not in json.dumps(c) for c in seen_prompts_by_call[-2:])

    # Scenario 7: Fresh session on same repo & question matches existing session exactly
    r_existing_again = client_existing.post(
        "/api/eval/compare",
        json={
            "question": "First question on repo A",
            "provider": "gemini",
            "model_id": "gemini-4-hydrogen",
            "api_key": "AIza-test",
            "modes": "both",
            "max_steps": 4,
        },
    ).json()
    client_fresh = TestClient(create_app(repo_a), base_url="http://127.0.0.1:8420")
    r_fresh = client_fresh.post(
        "/api/eval/compare",
        json={
            "question": "First question on repo A",
            "provider": "gemini",
            "model_id": "gemini-4-hydrogen",
            "api_key": "AIza-test",
            "modes": "both",
            "max_steps": 4,
        },
    ).json()
    assert r_existing_again["modes"]["atlas"]["total_tokens"] == r_fresh["modes"]["atlas"]["total_tokens"]
    assert r_existing_again["modes"]["grep_only"]["total_tokens"] == r_fresh["modes"]["grep_only"]["total_tokens"]
    assert r_existing_again["modes"]["atlas"]["steps"] == r_fresh["modes"]["atlas"]["steps"]

    # Scenario 5: Switching to Repo B (and rebuilding) reports Repo B cleanly without leaking Repo A
    repo_b = copy_fixture(tmp_path / "b", "python_entries_repo")
    client_b = TestClient(create_app(repo_b), base_url="http://127.0.0.1:8420")
    assert client_b.post("/api/build").status_code == 200
    r_b = client_b.post(
        "/api/eval/compare",
        json={
            "question": "Inspect entries in repo B",
            "provider": "gemini",
            "model_id": "gemini-4-hydrogen",
            "api_key": "AIza-test",
            "modes": "both",
            "max_steps": 4,
        },
    ).json()
    assert r_b["repo_name"] == "python_entries_repo"
    assert r_b["graph_hash"] != r_fresh["graph_hash"]
    assert all("First question on repo A" not in json.dumps(c) for c in seen_prompts_by_call[-4:])
