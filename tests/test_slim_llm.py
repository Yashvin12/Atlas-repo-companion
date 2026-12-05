"""CLI tests for the optional Anthropic Trigger phrasing path."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from atlas.slim_llm import AnthropicTriggerPhraser, SlimLLMError
from tests.support import run_atlas


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text(
        "def greet(name: str) -> str:\n    return f'hello {name}'\n",
        encoding="utf-8",
    )
    details: list[str] = []
    for name in ("Architecture", "Testing", "Release process"):
        facts = [
            f"- {name.lower()} fact {index:02d}: preserve this unique detail."
            for index in range(1, 18)
        ]
        details.append(f"## {name}\n\n" + "\n".join(facts))
    agents = "\n\n".join(
        [
            "# Fixture Instructions",
            "## Map",
            "- `CODEMAP.md` is the map.",
            "## Commands",
            "- `atlas build` then `atlas check`.",
            "## Query first, then read",
            "1. Query the graph before opening files.",
            *details,
        ]
    )
    (repo / "AGENTS.md").write_text(agents + "\n", encoding="utf-8")
    return repo


class _ProviderHandler(BaseHTTPRequestHandler):
    requests: list[dict[str, object]] = []
    response_status = 200
    response_text = "when the supplied details need a targeted read."

    def do_POST(self) -> None:  # noqa: N802 - required by BaseHTTPRequestHandler
        length = int(self.headers.get("content-length", "0"))
        raw = self.rfile.read(length)
        payload = json.loads(raw.decode("utf-8"))
        type(self).requests.append(
            {
                "path": self.path,
                "headers": {
                    key.lower(): value for key, value in self.headers.items()
                },
                "payload": payload,
            }
        )

        if type(self).response_status != 200:
            body = json.dumps({"error": "provider unavailable"}).encode("utf-8")
            self.send_response(type(self).response_status)
        else:
            body = json.dumps(
                {
                    "content": [
                        {"type": "text", "text": type(self).response_text}
                    ]
                }
            ).encode("utf-8")
            self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def provider() -> tuple[ThreadingHTTPServer, type[_ProviderHandler], str]:
    _ProviderHandler.requests = []
    _ProviderHandler.response_status = 200
    _ProviderHandler.response_text = (
        "when the supplied details need a targeted read."
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ProviderHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/v1/messages"
    try:
        yield server, _ProviderHandler, url
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _enable_provider(
    monkeypatch: pytest.MonkeyPatch, url: str, *, key: str = "test-key"
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", key)
    monkeypatch.setenv("ATLAS_SLIM_BASE_URL", url)
    monkeypatch.setenv("ATLAS_SLIM_MODEL", "test-model")


def test_cli_uses_provider_when_key_is_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, provider
) -> None:
    _server, handler, url = provider
    _enable_provider(monkeypatch, url)
    repo = _repo(tmp_path)

    result = run_atlas("slim", "--max-cost", "10", cwd=repo)

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert "(llm)" in result.stdout
    assert len(handler.requests) == 3
    for request in handler.requests:
        assert request["path"] == "/v1/messages"
        headers = request["headers"]
        assert headers["x-api-key"] == "test-key"
        assert headers["anthropic-version"] == "2023-06-01"
        payload = request["payload"]
        assert payload["model"] == "test-model"
        assert payload["max_tokens"] == 64
        prompt = payload["messages"][0]["content"]
        assert "Heading:" in prompt
        assert "Instruction block:" in prompt
        assert "GRAPH_TOPOLOGY_SENTINEL" not in json.dumps(payload)

    triggers = [
        path.read_text(encoding="utf-8").splitlines()[0]
        for path in sorted(repo.glob("skills/*/SKILL.md"))
    ]
    assert len(triggers) == 3
    assert all(
        trigger == "Trigger: when the supplied details need a targeted read."
        for trigger in triggers
    )


def test_cli_no_llm_bypasses_provider_and_cost_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, provider
) -> None:
    _server, handler, url = provider
    _enable_provider(monkeypatch, url)
    repo = _repo(tmp_path)

    result = run_atlas("slim", "--no-llm", "--max-cost", "0", cwd=repo)

    assert result.returncode == 0, result.stderr
    assert "heuristic" in result.stdout
    assert handler.requests == []


def test_cli_cap_aborts_before_provider_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, provider
) -> None:
    _server, handler, url = provider
    _enable_provider(monkeypatch, url)
    repo = _repo(tmp_path)
    before = (repo / "AGENTS.md").read_text(encoding="utf-8")

    result = run_atlas("slim", "--max-cost", "0", cwd=repo)

    assert result.returncode == 1
    assert "aborting before any LLM call" in result.stderr
    assert handler.requests == []
    assert (repo / "AGENTS.md").read_text(encoding="utf-8") == before
    assert not (repo / "skills").exists()


def test_cli_provider_failure_falls_back_without_losing_facts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, provider
) -> None:
    _server, handler, url = provider
    handler.response_status = 500
    _enable_provider(monkeypatch, url)
    repo = _repo(tmp_path)

    result = run_atlas("slim", "--max-cost", "10", cwd=repo)

    assert result.returncode == 0, result.stderr
    assert "(llm)" in result.stdout
    assert "LLM phrasing failed" in result.stderr
    assert len(handler.requests) == 3
    triggers = [
        path.read_text(encoding="utf-8").splitlines()[0]
        for path in sorted(repo.glob("skills/*/SKILL.md"))
    ]
    assert all(trigger.startswith("Trigger: when working on ") for trigger in triggers)
    assert "test-key" not in result.stderr


def test_anthropic_phraser_uses_injected_transport_without_network() -> None:
    captured: dict[str, object] = {}

    def transport(url: str, headers: dict[str, str], payload: dict) -> dict:
        captured["url"] = url
        captured["headers"] = headers
        captured["payload"] = payload
        return {"content": [{"type": "text", "text": "when details matter."}]}

    phraser = AnthropicTriggerPhraser(
        api_key="secret-value",
        model="test-model",
        base_url="https://example.test/v1/messages",
        transport=transport,
    )

    assert phraser.phrase_trigger(heading="Architecture", body="- one fact.") == (
        "when details matter."
    )
    assert captured["url"] == "https://example.test/v1/messages"
    assert captured["headers"]["x-api-key"] == "secret-value"
    assert captured["payload"]["model"] == "test-model"


def test_anthropic_phraser_requires_a_key() -> None:
    with pytest.raises(SlimLLMError, match="ANTHROPIC_API_KEY"):
        AnthropicTriggerPhraser(api_key="")
