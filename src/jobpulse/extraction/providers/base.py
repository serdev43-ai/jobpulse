"""Provider-agnostic LLM interface.

The extractor and the RAG answerer only see `LLMProvider`. Ollama (default, local, $0), Gemini
(optional free tier) and a scripted fake for tests implement it, so switching providers is an
env var, not a code change, and there is no framework lock-in.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, TypedDict


class Message(TypedDict):
    role: str  # "system" | "user" | "assistant"
    content: str


@dataclass(frozen=True)
class LLMResult:
    text: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    model_id: str


class LLMError(Exception):
    """Provider unreachable or failed after retries (network, 5xx, timeouts)."""


class LLMProvider(Protocol):
    name: str
    model_id: str

    async def generate_structured(
        self,
        messages: list[Message],
        json_schema: dict[str, Any] | None,
        *,
        temperature: float = 0.0,
        seed: int = 42,
    ) -> LLMResult:
        """Return the raw model text; with `json_schema` the text should be JSON matching it."""
        ...

    async def aclose(self) -> None: ...
