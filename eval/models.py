"""Model client protocol, stdlib HTTP provider adapters, and deterministic scripted client."""

from __future__ import annotations

import http.client
import json
import os
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

JsonTransport = Callable[[str, dict[str, str], dict[str, Any]], dict[str, Any]]


DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
DEFAULT_GROQ_MODEL = "meta-llama/llama-4-scout-17b-16e-instruct"
GOOGLE_AI_STUDIO_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
GROQ_BASE_URL = "https://api.groq.com/openai/v1/chat/completions"


@dataclass(frozen=True, slots=True)
class ToolCall:
    """Normalized tool invocation emitted by a model."""

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    thought_signature: str | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True, slots=True)
class ModelResponse:
    """Normalized single-turn response from a model client."""

    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    stop_reason: str = ""
    raw: dict[str, Any] | None = None
    reasoning_tokens: int = 0
    cached_tokens: int = 0
    total_tokens: int | None = None
    tool_input_tokens: int = 0
    api_requests: int = 1
    usage_source: str = "actual"


def _estimate_tokens_from_text(text: str) -> int:
    """Fallback ~4 chars/token estimate used ONLY when provider usage metadata is missing."""

    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def _estimate_response_tokens(text: str, tool_calls: Sequence[ToolCall]) -> int:
    parts: list[str] = []
    if text:
        parts.append(text)
    if tool_calls:
        parts.append(
            json.dumps(
                [{"name": tc.name, "arguments": tc.arguments} for tc in tool_calls],
                separators=(",", ":"),
                ensure_ascii=False,
            )
        )
    return _estimate_tokens_from_text("\n".join(parts))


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


_RETRY_IN_RE = re.compile(r"try again in\s+([0-9]+(?:\.[0-9]+)?)\s*(ms|s)\b", re.IGNORECASE)


def _retry_delay_seconds(exc: urllib.error.HTTPError, detail: str, attempt: int) -> float:
    retry_after = exc.headers.get("Retry-After") if exc.headers else None
    if retry_after:
        try:
            return min(max(float(retry_after) + 0.4, 0.5), 25.0)
        except ValueError:
            pass
    match = _RETRY_IN_RE.search(detail)
    if match:
        val = float(match.group(1))
        if match.group(2).lower() == "ms":
            val /= 1000.0
        return min(max(val + 0.4, 0.5), 25.0)
    return min(2.0 * (attempt + 1), 15.0)


def _post_json(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    *,
    timeout: float = 120.0,
    max_retries: int = 3,
) -> dict[str, Any]:
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    raw = ""
    for attempt in range(max_retries + 1):
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
            break
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc)
            if exc.code in (429, 503) and attempt < max_retries:
                time.sleep(_retry_delay_seconds(exc, detail, attempt))
                continue
            raise RuntimeError(f"HTTP {exc.code} from {url}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Network error calling {url}: {exc.reason}") from exc
        except UnicodeEncodeError as exc:
            raise ValueError(
                "Request headers or URL contain unsupported non-ASCII characters; "
                "check your API key and model ID."
            ) from exc
        except (TimeoutError, OSError, http.client.HTTPException) as exc:
            raise RuntimeError(f"Connection error calling {url}: {exc}") from exc
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid JSON from {url}: {exc}") from exc
    if not isinstance(parsed, dict):
        raise RuntimeError(f"Expected JSON object from {url}")
    return parsed


def _resolve_api_key(
    explicit: str | None, env_var: str | Sequence[str], provider: str
) -> str:
    env_vars = (env_var,) if isinstance(env_var, str) else tuple(env_var)
    if explicit is not None:
        value = explicit
    else:
        value = next(
            (os.environ.get(name, "") for name in env_vars if os.environ.get(name, "").strip()),
            "",
        )
    if not value.strip():
        joined = "` or `".join(env_vars)
        raise ValueError(f"Missing API key for {provider}: set `{joined}` or pass `api_key`.")
    cleaned = value.strip()
    if not cleaned.isascii() or any(ch.isspace() for ch in cleaned):
        raise ValueError(
            f"Invalid API key for {provider}: key must be plain ASCII without spaces, "
            "newlines, or special punctuation (like '—')."
        )
    return cleaned


class _HttpModelClient:
    """Shared base for stdlib HTTP model adapters."""

    def __init__(
        self,
        model_id: str,
        *,
        api_key: str | None,
        env_var: str | Sequence[str],
        provider_name: str,
        base_url: str,
        timeout: float = 120.0,
        transport: JsonTransport | None = None,
    ) -> None:
        self.model_id = model_id
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._transport = transport
        env_vars = (env_var,) if isinstance(env_var, str) else tuple(env_var)
        # Allow injected transport in offline tests without requiring env keys.
        if transport is None:
            self._api_key = _resolve_api_key(api_key, env_vars, provider_name)
        else:
            fallback = next(
                (os.environ.get(name, "") for name in env_vars if os.environ.get(name, "").strip()),
                "test-key",
            )
            self._api_key = api_key.strip() if api_key is not None and api_key.strip() else fallback
        if not model_id.isascii() or any(ch.isspace() for ch in model_id):
            raise ValueError(
                f"Invalid model_id {model_id!r}: must be plain ASCII without whitespace."
            )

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
        usage = data.get("usage")
        joined_text = "\n".join(t for t in texts if t)
        if isinstance(usage, dict) and any(
            k in usage
            for k in (
                "input_tokens",
                "output_tokens",
                "cache_creation_input_tokens",
                "cache_read_input_tokens",
            )
        ):
            base_in = int(usage.get("input_tokens") or 0)
            cache_create = int(usage.get("cache_creation_input_tokens") or 0)
            cache_read = int(usage.get("cache_read_input_tokens") or 0)
            in_tok = base_in + cache_create + cache_read
            out_tok = int(usage.get("output_tokens") or 0)
            c_tok = cache_read
            total_tok = in_tok + out_tok
            usage_source = "actual"
        else:
            in_tok = _estimate_tokens_from_text(
                json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
            )
            out_tok = _estimate_response_tokens(joined_text, tool_calls)
            c_tok = 0
            total_tok = in_tok + out_tok
            usage_source = "estimated"
        return ModelResponse(
            text=joined_text,
            tool_calls=tool_calls,
            input_tokens=in_tok,
            output_tokens=out_tok,
            stop_reason=str(data.get("stop_reason", "")),
            raw=data,
            cached_tokens=c_tok,
            total_tokens=total_tok,
            api_requests=1,
            usage_source=usage_source,
        )

    def fresh_instance(self) -> AnthropicModelClient:
        """Return a new isolated client instance with identical configuration."""

        return AnthropicModelClient(
            self.model_id,
            api_key=self._api_key,
            base_url=self.base_url,
            anthropic_version=self._anthropic_version,
            timeout=self.timeout,
            transport=self._transport,
        )


class OpenAIModelClient(_HttpModelClient):
    """Stdlib HTTP client for OpenAI Chat Completions API (and compatible endpoints)."""

    provider_name = "openai"

    def __init__(
        self,
        model_id: str,
        *,
        api_key: str | None = None,
        base_url: str = "https://api.openai.com/v1/chat/completions",
        env_var: str = "OPENAI_API_KEY",
        provider_name: str | None = None,
        timeout: float = 120.0,
        transport: JsonTransport | None = None,
    ) -> None:
        self._env_var = env_var
        super().__init__(
            model_id,
            api_key=api_key,
            env_var=env_var,
            provider_name=provider_name or self.provider_name,
            base_url=base_url,
            timeout=timeout,
            transport=transport,
        )

    @staticmethod
    def _format_messages(
        system_prompt: str,
        messages: list[dict[str, Any]],
        *,
        flatten_tools: bool = False,
    ) -> list[dict[str, Any]]:
        formatted: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        if not flatten_tools:
            for msg in messages:
                role = msg["role"]
                if role == "user":
                    formatted.append({"role": "user", "content": str(msg.get("content", ""))})
                elif role == "assistant":
                    tcs = msg.get("tool_calls") or []
                    content = msg.get("content")
                    entry: dict[str, Any] = {
                        "role": "assistant",
                        "content": str(content) if content else (None if tcs else ""),
                    }
                    if tcs:
                        entry["tool_calls"] = [
                            {
                                "id": tc["id"],
                                "type": "function",
                                "function": {
                                    "name": tc["name"],
                                    "arguments": json.dumps(
                                        tc.get("arguments") or {},
                                        separators=(",", ":"),
                                        ensure_ascii=False,
                                    ),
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

        # When tools are disabled (`tools=[]`), flatten prior tool_calls/tool messages into
        # plain-text user evidence so OpenAI-compatible/Groq endpoints (e.g. gpt-oss-20b)
        # do not imitate tool_calls and trigger HTTP 400 `tool_use_failed`.
        call_meta: dict[str, tuple[str, str]] = {}
        evidence_parts: list[str] = []

        def _append_user(text: str) -> None:
            if not text:
                return
            if formatted and formatted[-1]["role"] == "user":
                formatted[-1]["content"] = f"{formatted[-1]['content']}\n\n{text}"
            else:
                formatted.append({"role": "user", "content": text})

        def _flush_evidence() -> None:
            if evidence_parts:
                _append_user("\n\n".join(evidence_parts))
                evidence_parts.clear()

        for msg in messages:
            role = msg["role"]
            if role == "assistant":
                for tc in msg.get("tool_calls") or ():
                    args_str = json.dumps(
                        tc.get("arguments") or {},
                        separators=(",", ":"),
                        ensure_ascii=False,
                    )
                    call_meta[str(tc.get("id", ""))] = (str(tc.get("name", "tool")), args_str)
                text = str(msg.get("content") or "").strip()
                if text:
                    _flush_evidence()
                    formatted.append({"role": "assistant", "content": text})
            elif role == "tool":
                tc_id = str(msg.get("tool_call_id", ""))
                name, args_str = call_meta.get(tc_id, (str(msg.get("name", "tool")), "{}"))
                evidence_parts.append(
                    f"[Tool {name}({args_str})]\n{msg.get('content', '')}"
                )
            elif role == "user":
                _flush_evidence()
                _append_user(str(msg.get("content", "")))
        _flush_evidence()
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
        has_tool_history = any(
            m.get("role") == "tool" or bool(m.get("tool_calls")) for m in messages
        )
        flatten = bool(not tools and has_tool_history)
        payload: dict[str, Any] = {
            "model": self.model_id,
            "messages": self._format_messages(system_prompt, messages, flatten_tools=flatten),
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
            "User-Agent": "atlas-eval/0.1",
        }
        api_requests = 0
        max_attempts = 3
        attempt_payload = payload
        effective_payload = payload
        data: dict[str, Any] | None = None
        last_error: RuntimeError | None = None
        used_no_tools_fallback = False

        for attempt in range(1, max_attempts + 1):
            api_requests += 1
            effective_payload = attempt_payload
            try:
                data = self._send(self.base_url, headers, attempt_payload)
                break
            except RuntimeError as exc:
                last_error = exc
                msg = str(exc)
                is_tool_err = "tool_use_failed" in msg or "Tool choice is none" in msg
                is_parse_err = any(
                    tok in msg
                    for tok in (
                        "output_parse_failed",
                        "json_validate_failed",
                        "Parsing failed",
                        "could not be parsed",
                    )
                )
                if not (is_tool_err or is_parse_err) or attempt >= max_attempts:
                    raise RuntimeError(
                        f"{self.provider_name} request failed after {api_requests} attempt(s) "
                        f"for model {self.model_id}: {msg}"
                    ) from exc

                pseudo_json_call = (
                    "which was not in request.tools" in msg
                    and any(
                        tok in msg
                        for tok in (
                            '\\"name\\": \\"JSON\\"',
                            '"name": "JSON"',
                            '\\"symbols\\"',
                            '"symbols"',
                        )
                    )
                )

                if not tools or pseudo_json_call or (
                    is_parse_err and has_tool_history and attempt >= 2 and not used_no_tools_fallback
                ):
                    used_no_tools_fallback = True
                    retry_system = (
                        "Tools are disabled for this final response. Do NOT call any tool, emit channel/tool tags, or output 'name'/'arguments'. "
                        "Using ONLY the retrieved tool results, return ONLY a single valid JSON object with keys `symbols`, `call_chain`, `signatures`, `files`, `explanation`. "
                        "If any requested symbol was not found, report it as unresolved in `explanation` and NEVER invent signatures."
                    )
                    retry_prompt = (
                        "TOOLS ARE DISABLED. Do NOT output any tool call or intermediate prose. "
                        "Return ONLY a valid JSON object with keys: symbols (array), call_chain (array, [] if none), "
                        "signatures (object, {} if none), files (array), explanation (string)."
                    )
                    attempt_payload = {
                        **payload,
                        "messages": self._format_messages(
                            retry_system,
                            [
                                *messages,
                                {"role": "user", "content": retry_prompt},
                            ],
                            flatten_tools=True,
                        ),
                    }
                    attempt_payload.pop("tools", None)
                    # First final-JSON fallback uses json_object; if server-side JSON/output parsing
                    # still fails on the next attempt, retry without response_format and validate locally.
                    if is_parse_err and "response_format" in effective_payload:
                        attempt_payload.pop("response_format", None)
                    else:
                        attempt_payload["response_format"] = {"type": "json_object"}
                else:
                    retry_messages = list(attempt_payload["messages"])
                    if is_parse_err:
                        hint = (
                            "Previous generation could not be parsed. Do NOT mix natural-language reasoning with tool calls or partial JSON. "
                            "Either invoke a valid tool with valid JSON arguments to look up missing symbols, "
                            "or if all lookups are complete (or a symbol does not exist), return ONLY the final JSON object with keys `symbols`, `call_chain`, `signatures`, `files`, `explanation` (never invent missing signatures)."
                        )
                    else:
                        hint = (
                            "Previous tool call was rejected. Either call a valid tool with valid JSON arguments "
                            "or return ONLY the final JSON answer."
                        )
                    retry_messages.append({"role": "user", "content": hint})
                    attempt_payload = {**attempt_payload, "messages": retry_messages}

        if data is None:
            assert last_error is not None
            raise last_error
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
        usage = data.get("usage")
        text_out = str(message.get("content") or "")
        if isinstance(usage, dict) and any(
            k in usage for k in ("prompt_tokens", "completion_tokens", "total_tokens")
        ):
            completion_details = usage.get("completion_tokens_details")
            if not isinstance(completion_details, dict):
                completion_details = {}
            prompt_details = usage.get("prompt_tokens_details")
            if not isinstance(prompt_details, dict):
                prompt_details = {}
            in_tok = int(usage.get("prompt_tokens") or 0)
            out_tok = int(usage.get("completion_tokens") or 0)
            r_tok = int(completion_details.get("reasoning_tokens") or 0)
            c_tok = int(prompt_details.get("cached_tokens") or 0)
            raw_total = usage.get("total_tokens")
            total_tok = int(raw_total) if raw_total is not None else (in_tok + out_tok)
            usage_source = "actual"
        else:
            in_tok = _estimate_tokens_from_text(
                json.dumps(effective_payload, separators=(",", ":"), ensure_ascii=False)
            )
            out_tok = _estimate_response_tokens(text_out, tool_calls)
            r_tok = 0
            c_tok = 0
            total_tok = in_tok + out_tok
            usage_source = "estimated"
        return ModelResponse(
            text=text_out,
            tool_calls=tool_calls,
            input_tokens=in_tok,
            output_tokens=out_tok,
            stop_reason=str(choice.get("finish_reason") or ""),
            raw=data,
            reasoning_tokens=r_tok,
            cached_tokens=c_tok,
            total_tokens=total_tok,
            api_requests=api_requests,
            usage_source=usage_source,
        )

    def fresh_instance(self) -> OpenAIModelClient:
        """Return a new isolated client instance with identical configuration."""

        return OpenAIModelClient(
            self.model_id,
            api_key=self._api_key,
            base_url=self.base_url,
            env_var=self._env_var,
            provider_name=self.provider_name,
            timeout=self.timeout,
            transport=self._transport,
        )


class GroqModelClient(OpenAIModelClient):
    """Stdlib HTTP client for Groq's OpenAI-compatible Chat Completions API."""

    provider_name = "groq"

    def __init__(
        self,
        model_id: str = DEFAULT_GROQ_MODEL,
        *,
        api_key: str | None = None,
        base_url: str = GROQ_BASE_URL,
        timeout: float = 120.0,
        transport: JsonTransport | None = None,
    ) -> None:
        super().__init__(
            model_id,
            api_key=api_key,
            base_url=base_url,
            env_var="GROQ_API_KEY",
            provider_name="groq",
            timeout=timeout,
            transport=transport,
        )

    def fresh_instance(self) -> GroqModelClient:
        """Return a new isolated client instance with identical configuration."""

        return GroqModelClient(
            self.model_id,
            api_key=self._api_key,
            base_url=self.base_url,
            timeout=self.timeout,
            transport=self._transport,
        )


class GeminiModelClient(_HttpModelClient):
    """Stdlib HTTP client for Google AI Studio / Gemini `generateContent` REST API."""

    provider_name = "gemini"

    def __init__(
        self,
        model_id: str = DEFAULT_GEMINI_MODEL,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout: float = 120.0,
        transport: JsonTransport | None = None,
    ) -> None:
        resolved_base = (
            base_url
            or os.environ.get("GEMINI_BASE_URL", "").strip()
            or GOOGLE_AI_STUDIO_BASE_URL
        )
        super().__init__(
            model_id,
            api_key=api_key,
            env_var=("GEMINI_API_KEY", "GOOGLE_API_KEY"),
            provider_name="gemini",
            base_url=resolved_base,
            timeout=timeout,
            transport=transport,
        )

    @staticmethod
    def _sanitize_schema(schema: dict[str, Any]) -> dict[str, Any]:
        """Strip JSON Schema keywords rejected by Gemini `FunctionDeclaration.parameters`."""

        cleaned: dict[str, Any] = {}
        for key, value in schema.items():
            if key in ("default", "minimum", "maximum", "additionalProperties"):
                continue
            if key == "properties" and isinstance(value, dict):
                cleaned[key] = {
                    prop_name: GeminiModelClient._sanitize_schema(prop_schema)
                    if isinstance(prop_schema, dict)
                    else prop_schema
                    for prop_name, prop_schema in value.items()
                }
            elif key == "items" and isinstance(value, dict):
                cleaned[key] = GeminiModelClient._sanitize_schema(value)
            else:
                cleaned[key] = value
        return cleaned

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
                part: dict[str, Any] = {
                    "functionCall": {
                        "name": tc["name"],
                        "args": tc.get("arguments") or {},
                    }
                }
                if tc.get("thought_signature"):
                    part["thoughtSignature"] = tc["thought_signature"]
                parts.append(part)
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
            declarations: list[dict[str, Any]] = []
            for t in tools:
                decl: dict[str, Any] = {
                    "name": t["name"],
                    "description": t.get("description", ""),
                }
                raw_schema = t.get("inputSchema")
                if isinstance(raw_schema, dict) and raw_schema.get("properties"):
                    decl["parameters"] = self._sanitize_schema(raw_schema)
                declarations.append(decl)
            payload["tools"] = [{"functionDeclarations": declarations}]
        headers = {
            "x-goog-api-key": self._api_key,
            "Content-Type": "application/json",
        }
        data = self._send(url, headers, payload)
        candidates = data.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            feedback = data.get("promptFeedback")
            if isinstance(feedback, dict) and feedback.get("blockReason"):
                raise RuntimeError(
                    f"Gemini blocked request ({feedback.get('blockReason')})"
                )
            raise RuntimeError("Gemini returned no candidates in response.")
        candidate = candidates[0] if isinstance(candidates[0], dict) else {}
        content = candidate.get("content")
        parts = content.get("parts") if isinstance(content, dict) else []
        if not isinstance(parts, list):
            parts = []
        texts: list[str] = []
        tool_calls: list[ToolCall] = []
        for idx, part in enumerate(parts):
            if not isinstance(part, dict):
                continue
            if "text" in part and not part.get("thought"):
                texts.append(str(part["text"]))
            if "functionCall" in part:
                fc = part["functionCall"] or {}
                args = fc.get("args")
                sig = part.get("thoughtSignature")
                tool_calls.append(
                    ToolCall(
                        id=f"gemini-call-{idx + 1}",
                        name=str(fc.get("name", "")),
                        arguments=args if isinstance(args, dict) else {},
                        thought_signature=str(sig) if isinstance(sig, str) and sig else None,
                    )
                )
        usage = data.get("usageMetadata")
        joined_text = "\n".join(t for t in texts if t)
        if isinstance(usage, dict) and any(
            k in usage
            for k in (
                "promptTokenCount",
                "candidatesTokenCount",
                "totalTokenCount",
                "thoughtsTokenCount",
                "cachedContentTokenCount",
                "toolUsePromptTokenCount",
            )
        ):
            prompt_tok = int(usage.get("promptTokenCount") or 0)
            tool_use_tok = int(usage.get("toolUsePromptTokenCount") or 0)
            cand_tok = int(usage.get("candidatesTokenCount") or 0)
            thoughts_tok = int(usage.get("thoughtsTokenCount") or 0)
            cached_tok = int(usage.get("cachedContentTokenCount") or 0)
            in_tok = prompt_tok + tool_use_tok
            out_tok = cand_tok
            raw_total = usage.get("totalTokenCount")
            total_tok = (
                int(raw_total)
                if raw_total is not None
                else (in_tok + out_tok + thoughts_tok)
            )
            usage_source = "actual"
        else:
            in_tok = _estimate_tokens_from_text(
                json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
            )
            out_tok = _estimate_response_tokens(joined_text, tool_calls)
            thoughts_tok = 0
            cached_tok = 0
            tool_use_tok = 0
            total_tok = in_tok + out_tok
            usage_source = "estimated"
        return ModelResponse(
            text=joined_text,
            tool_calls=tool_calls,
            input_tokens=in_tok,
            output_tokens=out_tok,
            stop_reason=str(candidate.get("finishReason") or ""),
            raw=data,
            reasoning_tokens=thoughts_tok,
            cached_tokens=cached_tok,
            total_tokens=total_tok,
            tool_input_tokens=tool_use_tok,
            api_requests=1,
            usage_source=usage_source,
        )

    def fresh_instance(self) -> GeminiModelClient:
        """Return a new isolated client instance with identical configuration."""

        return GeminiModelClient(
            self.model_id,
            api_key=self._api_key,
            base_url=self.base_url,
            timeout=self.timeout,
            transport=self._transport,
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
    """Instantiate a `ModelClient` for `provider` (`anthropic`, `openai`, `gemini`, or `groq`)."""

    normalized = provider.strip().lower()
    if normalized == "anthropic":
        return AnthropicModelClient(model_id, **kwargs)
    if normalized == "openai":
        return OpenAIModelClient(model_id, **kwargs)
    if normalized == "gemini":
        return GeminiModelClient(model_id, **kwargs)
    if normalized == "groq":
        return GroqModelClient(model_id, **kwargs)
    raise ValueError(f"Unsupported model provider: {provider!r}")
