"""Optional Gemini provider (Google AI Studio free-tier key) via the `google-genai` SDK.

Only used when LLM_PROVIDER=gemini and GEMINI_API_KEY is set; install with
`uv sync --extra gemini`. Free-tier requests may be used by Google to improve its products —
that is why only PII-redacted text ever reaches a provider. A per-process token bucket keeps
us under the configured requests-per-minute.

Not exercised in CI (no key there); the request/response mapping follows the SDK docs for the
pinned version.
"""

from __future__ import annotations

import time
from typing import Any

from jobpulse.extraction.providers.base import LLMError, LLMResult, Message
from jobpulse.ingestion.ratelimit import TokenBucket


class GeminiProvider:
    name = "gemini"

    def __init__(self, model: str, api_key: str, *, rpm: int = 10) -> None:
        try:
            from google import genai  # type: ignore[import-not-found,unused-ignore]
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise LLMError("google-genai not installed: uv sync --extra gemini") from exc
        self.model_id = model
        self._genai = genai
        self._client = genai.Client(api_key=api_key)
        self._bucket = TokenBucket(rate=rpm / 60.0, capacity=1)

    async def aclose(self) -> None:
        return None

    async def generate_structured(
        self,
        messages: list[Message],
        json_schema: dict[str, Any] | None,
        *,
        temperature: float = 0.0,
        seed: int = 42,
    ) -> LLMResult:
        from google.genai import types  # type: ignore[import-not-found,unused-ignore]

        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        contents = [
            types.Content(
                role="model" if m["role"] == "assistant" else "user",
                parts=[types.Part(text=m["content"])],
            )
            for m in messages
            if m["role"] != "system"
        ]
        config_kwargs: dict[str, Any] = {
            "temperature": temperature,
            "seed": seed,
            "system_instruction": system or None,
        }
        if json_schema is not None:
            config_kwargs["response_mime_type"] = "application/json"
            config_kwargs["response_json_schema"] = json_schema
        await self._bucket.acquire_async()
        started = time.perf_counter()
        try:
            resp = await self._client.aio.models.generate_content(
                model=self.model_id,
                contents=contents,
                config=types.GenerateContentConfig(**config_kwargs),
            )
        except Exception as exc:
            raise LLMError(f"gemini call failed: {exc}") from exc
        usage = getattr(resp, "usage_metadata", None)
        return LLMResult(
            text=resp.text or "",
            input_tokens=int(getattr(usage, "prompt_token_count", 0) or 0),
            output_tokens=int(getattr(usage, "candidates_token_count", 0) or 0),
            latency_ms=round((time.perf_counter() - started) * 1000),
            model_id=self.model_id,
        )
