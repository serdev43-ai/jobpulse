"""Ollama provider: local models via the HTTP API (`POST /api/chat`).

`format` = JSON schema makes Ollama constrain decoding to that schema (structured outputs);
temperature 0 + fixed seed make answers reproducible; `num_ctx` is raised because vacancies plus
the prompt exceed Ollama's small default context. Token counts come from `prompt_eval_count`
and `eval_count` in the response.
"""

from __future__ import annotations

import time
from typing import Any

import httpx
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

from jobpulse.extraction.providers.base import LLMError, LLMResult, Message


class _RetryableError(Exception):
    pass


class OllamaProvider:
    name = "ollama"

    def __init__(
        self,
        model: str,
        base_url: str = "http://localhost:11434",
        *,
        timeout_s: float = 180.0,
        num_ctx: int = 8192,
        max_attempts: int = 3,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.model_id = model
        self.num_ctx = num_ctx
        self.max_attempts = max_attempts
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"), timeout=timeout_s, transport=transport
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def generate_structured(
        self,
        messages: list[Message],
        json_schema: dict[str, Any] | None,
        *,
        temperature: float = 0.0,
        seed: int = 42,
    ) -> LLMResult:
        body: dict[str, Any] = {
            "model": self.model_id,
            "messages": list(messages),
            "stream": False,
            "options": {"temperature": temperature, "seed": seed, "num_ctx": self.num_ctx},
        }
        if json_schema is not None:
            body["format"] = json_schema
        try:
            async for attempt in AsyncRetrying(
                retry=retry_if_exception_type((_RetryableError, httpx.TransportError)),
                stop=stop_after_attempt(self.max_attempts),
                wait=wait_exponential_jitter(multiplier=2, max=60, jitter=2),
                reraise=True,
            ):
                with attempt:
                    started = time.perf_counter()
                    r = await self._client.post("/api/chat", json=body)
                    if r.status_code >= 500 or r.status_code == 429:
                        raise _RetryableError(f"ollama HTTP {r.status_code}: {r.text[:200]}")
                    if r.status_code >= 400:
                        raise LLMError(f"ollama HTTP {r.status_code}: {r.text[:300]}")
                    data = r.json()
                    return LLMResult(
                        text=str(data.get("message", {}).get("content", "")),
                        input_tokens=int(data.get("prompt_eval_count") or 0),
                        output_tokens=int(data.get("eval_count") or 0),
                        latency_ms=round((time.perf_counter() - started) * 1000),
                        model_id=self.model_id,
                    )
        except (_RetryableError, httpx.TransportError) as exc:
            raise LLMError(f"ollama unavailable: {exc}") from exc
        raise LLMError("unreachable")  # pragma: no cover


async def list_local_models(base_url: str, timeout_s: float = 5.0) -> list[str]:
    async with httpx.AsyncClient(base_url=base_url, timeout=timeout_s) as c:
        r = await c.get("/api/tags")
        r.raise_for_status()
        return [m["name"] for m in r.json().get("models", [])]
