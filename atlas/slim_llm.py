"""Optional public-LLM Trigger phrasing for ``atlas slim``.

The provider is deliberately narrow: it receives only a relocated heading and
its instruction block, and may return only a one-line Trigger phrase.  It never
reads the Code Graph, and the deterministic structural path remains available
through ``--no-llm``.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Callable

DEFAULT_MODEL = "claude-sonnet-4-20250514"
DEFAULT_BASE_URL = "https://api.anthropic.com/v1/messages"
DEFAULT_TIMEOUT_SECONDS = 30.0
ANTHROPIC_VERSION = "2023-06-01"

SYSTEM_PROMPT = (
    "You write one-line Trigger headers for Atlas Triggered Skills. "
    "Use only the supplied heading and instruction block. Do not add facts, "
    "commands, paths, or structural claims. Return only a concise lowercase "
    "trigger phrase; do not include a bullet, quotes, or a 'Trigger:' prefix."
)

JsonTransport = Callable[[str, dict[str, str], dict[str, Any]], dict[str, Any]]


class SlimLLMError(RuntimeError):
    """Raised when optional Trigger phrasing cannot be obtained safely."""


def _prompt_for(*, heading: str, body: str) -> str:
    return (
        f"Heading: {heading or 'preamble'}\n\n"
        "Instruction block:\n"
        f"{body}\n\n"
        "Return the single Trigger phrase now."
    )


def _extract_text(data: dict[str, Any]) -> str:
    content = data.get("content")
    if not isinstance(content, list):
        raise SlimLLMError("Anthropic response did not contain a content list")
    parts: list[str] = []
    for block in content:
        if (
            isinstance(block, dict)
            and block.get("type") == "text"
            and isinstance(block.get("text"), str)
        ):
            parts.append(block["text"])
    text = " ".join(part.strip() for part in parts if part.strip()).strip()
    if not text:
        raise SlimLLMError("Anthropic response did not contain text")
    return text


def _post_json(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc)
        raise SlimLLMError(
            f"HTTP {exc.code} from Trigger provider: {detail[:240]}"
        ) from exc
    except urllib.error.URLError as exc:
        raise SlimLLMError(
            f"network error from Trigger provider: {exc.reason}"
        ) from exc

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SlimLLMError("Trigger provider returned invalid JSON") from exc
    if not isinstance(parsed, dict):
        raise SlimLLMError("Trigger provider returned a non-object response")
    return parsed


class AnthropicTriggerPhraser:
    """Small stdlib client for Anthropic Messages API Trigger phrasing.

    The response is sanitized by ``atlas.slim``; this class only validates the
    transport shape.  It deliberately has no graph access.
    """

    provider_name = "anthropic"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        transport: JsonTransport | None = None,
    ) -> None:
        key = (
            api_key
            if api_key is not None
            else os.environ.get("ANTHROPIC_API_KEY", "")
        )
        if not key.strip():
            raise SlimLLMError(
                "ANTHROPIC_API_KEY is not set; use --no-llm for the offline path"
            )
        self._api_key = key.strip()
        self.model = model or os.environ.get("ATLAS_SLIM_MODEL") or DEFAULT_MODEL
        self.base_url = (
            base_url
            or os.environ.get("ATLAS_SLIM_BASE_URL")
            or DEFAULT_BASE_URL
        ).rstrip("/")
        self.timeout = timeout
        self._transport = transport

    def phrase_trigger(self, *, heading: str, body: str) -> str:
        payload = {
            "model": self.model,
            "max_tokens": 64,
            "temperature": 0,
            "system": SYSTEM_PROMPT,
            "messages": [
                {
                    "role": "user",
                    "content": _prompt_for(heading=heading, body=body),
                }
            ],
        }
        headers = {
            "x-api-key": self._api_key,
            "anthropic-version": ANTHROPIC_VERSION,
            "content-type": "application/json",
            "accept": "application/json",
        }
        if self._transport is not None:
            response = self._transport(self.base_url, headers, payload)
        else:
            response = _post_json(
                self.base_url,
                headers,
                payload,
                timeout=self.timeout,
            )
        if not isinstance(response, dict):
            raise SlimLLMError("Trigger provider returned a non-object response")
        return _extract_text(response)


def trigger_phraser_from_environment() -> AnthropicTriggerPhraser | None:
    """Return an Anthropic phraser only when the optional key is present."""

    if not os.environ.get("ANTHROPIC_API_KEY", "").strip():
        return None
    return AnthropicTriggerPhraser()
