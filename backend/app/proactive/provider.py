"""LLM provider abstraction – any OpenAI-compatible chat completions endpoint."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import httpx

log = logging.getLogger("lumora.ai")


class ProviderError(Exception):
    def __init__(self, message: str, code: str = "provider_error"):
        super().__init__(message)
        self.code = code


@dataclass
class LLMResult:
    text: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class LLMProvider(Protocol):
    name: str

    async def complete(self, system: str, user: str, *, json_mode: bool = True) -> LLMResult: ...


class OpenAICompatibleProvider:
    """Works with DeepSeek, OpenAI, Moonshot, Qwen compatible endpoints."""

    name = "openai_compatible"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        *,
        timeout: float = 90.0,
        temperature: float = 0.2,
        max_tokens: int = 2400,
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.temperature = temperature
        self.max_tokens = max_tokens

    async def complete(self, system: str, user: str, *, json_mode: bool = True) -> LLMResult:
        payload: dict[str, object] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "stream": False,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    f"{self.base_url}/chat/completions", json=payload, headers=headers
                )
        except httpx.TimeoutException as exc:
            raise ProviderError("provider timeout", "timeout") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"provider network error: {type(exc).__name__}", "network") from exc

        if response.status_code != 200:
            # Never surface response bodies: they can echo request content.
            raise ProviderError(f"provider http {response.status_code}", f"http_{response.status_code}")
        try:
            data = response.json()
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderError("provider returned malformed payload", "bad_payload") from exc
        usage = data.get("usage") or {}
        return LLMResult(
            text=str(content or ""),
            model=str(data.get("model") or self.model),
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
        )


def build_provider(settings) -> LLMProvider | None:
    if not settings.ai_configured:
        return None
    return OpenAICompatibleProvider(
        settings.ai_base_url,
        settings.ai_api_key,
        settings.ai_model,
        timeout=settings.ai_timeout_seconds,
        temperature=settings.ai_temperature,
    )
