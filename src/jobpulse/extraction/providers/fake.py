"""Scripted provider for tests: deterministic, no network.

Give it a list of responses (consumed in order) or a function of the messages. Token counts are
the word counts of prompt and answer so cost/latency plumbing can be asserted.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from jobpulse.extraction.providers.base import LLMError, LLMResult, Message

Responder = Callable[[list[Message]], str]


class FakeProvider:
    name = "fake"

    def __init__(
        self,
        responses: Sequence[str | Exception] | Responder,
        model_id: str = "fake-model",
    ) -> None:
        self.model_id = model_id
        self.calls: list[list[Message]] = []
        self._responder: Responder | None = None
        self._queue: list[str | Exception] = []
        if callable(responses):
            self._responder = responses
        else:
            self._queue = list(responses)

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
        self.calls.append(list(messages))
        if self._responder is not None:
            text = self._responder(messages)
        else:
            if not self._queue:
                raise LLMError("fake provider has no scripted response left")
            item = self._queue.pop(0)
            if isinstance(item, Exception):
                raise item
            text = item
        prompt_words = sum(len(m["content"].split()) for m in messages)
        return LLMResult(text, prompt_words, len(text.split()), 1, self.model_id)
