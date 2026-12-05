"""Model client protocol, stdlib HTTP provider adapters, and deterministic scripted client."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

JsonTransport = Callable[[str, dict[str, str], dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True, slots=True)
class ToolCall:
    """Normalized tool invocation emitted by a model."""

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ModelResponse:
    """Normalized single-turn response from a model client."""

    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    stop_reason: str = ""
    raw: dict[str, Any] | None = None


@runtime_checkable
class ModelClient(Protocol):
    """Protocol implemented by all Eval Suite model clients."""

    model_id: str

    def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        temperature: float = 0.0,
        max_tokens: int = 4096,
    ) -> ModelResponse:
        """Execute one model generation step."""


def _post_json(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    *,
    timeout: float = 120.0,
) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc)
        raise RuntimeError(f"HTTP {exc.code} from {url}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network error calling {url}: {exc.reason}") from exc
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise RuntimeError(f"Expected JSON object from {url}")
    return parsed


def _resolve_api_key(explicit: str | None, env_var: str, provider: str) -> str:
    value = explicit if explicit is not None else os.environ.get(env_var, "")
    if not value.strip():
        raise ValueError(f"Missing API key for {provider}: set `{env_var}` or pass `api_key`.")
    return value.strip()


class _HttpModelClient:
    """Shared base for stdlib HTTP model adapters."""

    def __init__(
        self,
        model_id: str,
        *,
        api_key: str | None,
        env_var: str,
        provider_name: str,
        base_url: str,
        timeout: float = 120.0,
        transport: JsonTransport | None = None,
    ) -> None:
        self.model_id = model_id
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._transport = transport
        # Allow injected transport in offline tests without requiring env keys.
        self._api_key = (
            api_key
            if (api_key is not None or transport is None)
            else os.environ.get(env_var, "test-key")
        )
        if transport is None:
            self._api_key = _resolve_api_key(api_key, env_var, provider_name)
        elif not self._api_key:
            self._api_key = "test-key"

    def _send(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        if self._transport is not None:
            return self._transport(url, headers, payload)
        return _post_json(url, headers, payload, timeout=self.timeout)


def _format_batched_tool_messages(
    messages: list[dict[str, Any]],
    *,
    make_tool_part: Callable[[dict[str, Any]], dict[str, Any]],
    make_user_msg: Callable[[str], dict[str, Any]],
    make_assistant_msg: Callable[[dict[str, Any]], dict[str, Any]],
    make_tool_batch_msg: Callable[[list[dict[str, Any]]], dict[str, Any]],
) -> list[dict[str, Any]]:
    """Group consecutive `tool` role messages into a single provider turn."""

    formatted: list[dict[str, Any]] = []
    pending_tools: list[dict[str, Any]] = []

    def flush_tools() -> None:
        if pending_tools:
            formatted.append(make_tool_batch_msg(list(pending_tools)))
            pending_tools.clear()

    for msg in messages:
        role = msg["role"]
        if role == "tool":
            pending_tools.append(make_tool_part(msg))
            continue
        flush_tools()
        if role == "user":
            formatted.append(make_user_msg(str(msg.get("content", ""))))
        elif role == "assistant":
            formatted.append(make_assistant_msg(msg))
    flush_tools()
    return formatted


class AnthropicModelClient(_HttpModelClient):
    """Stdlib HTTP client for Anthropic Messages API."""

    provider_name = "anthropic"

    def __init__(
        self,
        model_id: str,
        *,
        api_key: str | None = None,
        base_url: str = "https://api.anthropic.com/v1/messages",
        anthropic_version: str = "2023-06-01",
        timeout: float = 120.0,
        transport: JsonTransport | None = None,
    ) -> None:
        super().__init__(
            model_id,
            api_key=api_key,
            env_var="ANTHROPIC_API_KEY",
            provider_name="anthropic",
            base_url=base_url,
            timeout=timeout,
            transport=transport,
        )
        self._anthropic_version = anthropic_version

    @staticmethod
    def _format_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        def _assistant_msg(msg: dict[str, Any]) -> dict[str, Any]:
            blocks: list[dict[str, Any]] = []
            text = msg.get("content") or ""
            if text:
                blocks.append({"type": "text", "text": str(text)})
            for tc in msg.get("tool_calls") or ():
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": tc["id"],
                        "name": tc["name"],
                        "input": tc.get("arguments") or {},
                    }
                )
            return {"role": "assistant", "content": blocks or [{"type": "text", "text": ""}]}

        return _format_batched_tool_messages(
            messages,
            make_tool_part=lambda m: {
                "type": "tool_result",
                "tool_use_id": m["tool_call_id"],
                "content": str(m.get("content", "")),
            },
            make_user_msg=lambda text: {"role": "user", "content": text},
            make_assistant_msg=_assistant_msg,
            make_tool_batch_msg=lambda parts: {"role": "user", "content": parts},
        )

    def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        temperature: float = 0.0,
        max_tokens: int = 4096,
    ) -> ModelResponse:
        payload: dict[str, Any] = {
            "model": self.model_id,
            "system": system_prompt,
            "messages": self._format_messages(messages),
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            payload["tools"] = [
                {
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "input_schema": t.get("inputSchema", {"type": "object", "properties": {}}),
                }
                for t in tools
            ]
        headers = {
            "x-api-key": self._api_key,
            "anthropic-version": self._anthropic_version,
            "content-type": "application/json",
        }
        data = self._send(self.base_url, headers, payload)
        texts: list[str] = []
        tool_calls: list[ToolCall] = []
        for block in data.get("content", []):
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text":
                texts.append(str(block.get("text", "")))
            elif block.get("type") == "tool_use":
                raw_input = block.get("input")
                tool_calls.append(
                    ToolCall(
                        id=str(block.get("id", "")),
                        name=str(block.get("name", "")),
                        arguments=raw_input if isinstance(raw_input, dict) else {},
                    )
                )
        usage = data.get("usage") or {}
        return ModelResponse(
            text="\n".join(t for t in texts if t),
            tool_calls=tool_calls,
            input_tokens=int(usage.get("input_tokens", 0)),
            output_tokens=int(usage.get("output_tokens", 0)),
            stop_reason=str(data.get("stop_reason", "")),
            raw=data,
        )


class OpenAIModelClient(_HttpModelClient):
    """Stdlib HTTP client for OpenAI Chat Completions API."""

    provider_name = "openai"

    def __init__(
        self,
        model_id: str,
        *,
        api_key: str | None = None,
        base_url: str = "https://api.openai.com/v1/chat/completions",
        timeout: float = 120.0,
        transport: JsonTransport | None = None,
    ) -> None:
        super().__init__(
            model_id,
            api_key=api_key,
            env_var="OPENAI_API_KEY",
            provider_name="openai",
            base_url=base_url,
            timeout=timeout,
            transport=transport,
        )

    @staticmethod
    def _format_messages(system_prompt: str, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        formatted: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for msg in messages:
            role = msg["role"]
            if role == "user":
                formatted.append({"role": "user", "content": str(msg.get("content", ""))})
            elif role == "assistant":
                entry: dict[str, Any] = {"role": "assistant", "content": msg.get("content") or ""}
                tcs = msg.get("tool_calls") or []
                if tcs:
                    entry["tool_calls"] = [
                        {
                            "id": tc["id"],
                            "type": "function",
                            "function": {
                                "name": tc["name"],
                                "arguments": json.dumps(tc.get("arguments") or {}),
                            },
                        }
                        for tc in tcs
                    ]
                formatted.append(entry)
            elif role == "tool":
                formatted.append(
                    {
                        "role": "tool",
                        "tool_call_id": msg["tool_call_id"],
                        "content": str(msg.get("content", "")),
                    }
                )
        return formatted

    def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        temperature: float = 0.0,
        max_tokens: int = 4096,
    ) -> ModelResponse:
        payload: dict[str, Any] = {
            "model": self.model_id,
            "messages": self._format_messages(system_prompt, messages),
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t.get("description", ""),
                        "parameters": t.get("inputSchema", {"type": "object", "properties": {}}),
                    },
                }
                for t in tools
            ]
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        data = self._send(self.base_url, headers, payload)
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        tool_calls: list[ToolCall] = []
        for tc in message.get("tool_calls") or []:
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments", "{}")
            try:
                parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            except json.JSONDecodeError:
                parsed_args = {}
            tool_calls.append(
                ToolCall(
                    id=str(tc.get("id", "")),
                    name=str(fn.get("name", "")),
                    arguments=parsed_args if isinstance(parsed_args, dict) else {},
                )
            )
        usage = data.get("usage") or {}
        return ModelResponse(
            text=str(message.get("content") or ""),
            tool_calls=tool_calls,
            input_tokens=int(usage.get("prompt_tokens", 0)),
            output_tokens=int(usage.get("completion_tokens", 0)),
            stop_reason=str(choice.get("finish_reason", "")),
            raw=data,
        )


class GeminiModelClient(_HttpModelClient):
    """Stdlib HTTP client for Google Gemini `generateContent` REST API."""

    provider_name = "gemini"

    def __init__(
        self,
        model_id: str,
        *,
        api_key: str | None = None,
        base_url: str = "https://generativelanguage.googleapis.com/v1beta/models",
        timeout: float = 120.0,
        transport: JsonTransport | None = None,
    ) -> None:
        super().__init__(
            model_id,
            api_key=api_key,
            env_var="GEMINI_API_KEY",
            provider_name="gemini",
            base_url=base_url,
            timeout=timeout,
            transport=transport,
        )

    @staticmethod
    def _format_contents(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        def _tool_part(msg: dict[str, Any]) -> dict[str, Any]:
            raw_content = str(msg.get("content", ""))
            try:
                result_obj = json.loads(raw_content)
            except json.JSONDecodeError:
                result_obj = {"output": raw_content}
            return {
                "functionResponse": {
                    "name": msg.get("name", "tool"),
                    "response": result_obj if isinstance(result_obj, dict) else {"result": result_obj},
                }
            }

        def _assistant_msg(msg: dict[str, Any]) -> dict[str, Any]:
            parts: list[dict[str, Any]] = []
            text = msg.get("content") or ""
            if text:
                parts.append({"text": str(text)})
            for tc in msg.get("tool_calls") or ():
                parts.append(
                    {
                        "functionCall": {
                            "name": tc["name"],
                            "args": tc.get("arguments") or {},
                        }
                    }
                )
            return {"role": "model", "parts": parts or [{"text": ""}]}

        return _format_batched_tool_messages(
            messages,
            make_tool_part=_tool_part,
            make_user_msg=lambda text: {"role": "user", "parts": [{"text": text}]},
            make_assistant_msg=_assistant_msg,
            make_tool_batch_msg=lambda parts: {"role": "user", "parts": parts},
        )

    def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        temperature: float = 0.0,
        max_tokens: int = 4096,
    ) -> ModelResponse:
        url = f"{self.base_url}/{self.model_id}:generateContent"
        payload: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": self._format_contents(messages),
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_tokens,
            },
        }
        if tools:
            payload["tools"] = [
                {
                    "functionDeclarations": [
                        {
                            "name": t["name"],
                            "description": t.get("description", ""),
                            "parameters": t.get("inputSchema", {"type": "object", "properties": {}}),
                        }
                        for t in tools
                    ]
                }
            ]
        headers = {
            "x-goog-api-key": self._api_key,
            "Content-Type": "application/json",
        }
        data = self._send(url, headers, payload)
        candidate = (data.get("candidates") or [{}])[0]
        parts = (candidate.get("content") or {}).get("parts") or []
        texts: list[str] = []
        tool_calls: list[ToolCall] = []
        for idx, part in enumerate(parts):
            if not isinstance(part, dict):
                continue
            if "text" in part:
                texts.append(str(part["text"]))
            if "functionCall" in part:
                fc = part["functionCall"] or {}
                args = fc.get("args")
                tool_calls.append(
                    ToolCall(
                        id=f"gemini-call-{idx + 1}",
                        name=str(fc.get("name", "")),
                        arguments=args if isinstance(args, dict) else {},
                    )
                )
        usage = data.get("usageMetadata") or {}
        return ModelResponse(
            text="\n".join(t for t in texts if t),
            tool_calls=tool_calls,
            input_tokens=int(usage.get("promptTokenCount", 0)),
            output_tokens=int(usage.get("candidatesTokenCount", 0)),
            stop_reason=str(candidate.get("finishReason", "")),
            raw=data,
        )


class ScriptedModelClient:
    """Deterministic offline model client for Eval Suite tests."""

    provider_name = "scripted"

    def __init__(
        self,
        responses: Sequence[ModelResponse] | None = None,
        *,
        model_id: str = "claude-sonnet-4-20250514",
        handler: Callable[..., ModelResponse] | None = None,
    ) -> None:
        self.model_id = model_id
        self._responses = list(responses or ())
        self._handler = handler
        self._index = 0
        self.calls: list[dict[str, Any]] = []

    def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        temperature: float = 0.0,
        max_tokens: int = 4096,
    ) -> ModelResponse:
        self.calls.append(
            {
                "system_prompt": system_prompt,
                "messages": list(messages),
                "tools": list(tools),
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
        )
        if self._handler is not None:
            return self._handler(
                system_prompt=system_prompt,
                messages=messages,
                tools=tools,
                temperature=temperature,
                max_tokens=max_tokens,
                call_index=len(self.calls) - 1,
            )
        if self._index >= len(self._responses):
            raise RuntimeError("ScriptedModelClient exhausted all scripted responses.")
        resp = self._responses[self._index]
        self._index += 1
        return resp


def create_model_client(provider: str, model_id: str, **kwargs: Any) -> ModelClient:
    """Instantiate a `ModelClient` for `provider` (`anthropic`, `openai`, or `gemini`)."""

    normalized = provider.strip().lower()
    if normalized == "anthropic":
        return AnthropicModelClient(model_id, **kwargs)
    if normalized == "openai":
        return OpenAIModelClient(model_id, **kwargs)
    if normalized == "gemini":
        return GeminiModelClient(model_id, **kwargs)
    raise ValueError(f"Unsupported model provider: {provider!r}")
