import asyncio
import json

import httpx
import pytest
import respx

from jobpulse.extraction.providers.base import LLMError
from jobpulse.extraction.providers.ollama import OllamaProvider

pytestmark = pytest.mark.unit


def test_ollama_request_and_usage_mapping() -> None:
    async def run() -> None:
        with respx.mock(base_url="http://ollama:11434") as router:
            route = router.post("/api/chat").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "message": {"content": '{"skills": []}'},
                        "prompt_eval_count": 120,
                        "eval_count": 7,
                    },
                )
            )
            p = OllamaProvider("qwen2.5:7b-instruct", "http://ollama:11434", num_ctx=4096)
            res = await p.generate_structured(
                [{"role": "user", "content": "hi"}], {"type": "object"}, seed=7
            )
            await p.aclose()
            body = json.loads(route.calls.last.request.content)
            assert body["format"] == {"type": "object"}
            assert body["options"] == {"temperature": 0.0, "seed": 7, "num_ctx": 4096}
            assert body["stream"] is False
            assert res.input_tokens == 120
            assert res.output_tokens == 7
            assert res.model_id == "qwen2.5:7b-instruct"

    asyncio.run(run())


def test_ollama_down_raises_llm_error_after_retries() -> None:
    async def run() -> None:
        with respx.mock(base_url="http://ollama:11434") as router:
            router.post("/api/chat").mock(side_effect=httpx.ConnectError("refused"))
            p = OllamaProvider("m", "http://ollama:11434", max_attempts=1)
            with pytest.raises(LLMError, match="unavailable"):
                await p.generate_structured([{"role": "user", "content": "x"}], None)
            await p.aclose()

    asyncio.run(run())


def test_ollama_4xx_is_not_retried() -> None:
    async def run() -> None:
        with respx.mock(base_url="http://ollama:11434") as router:
            route = router.post("/api/chat").mock(
                return_value=httpx.Response(404, text="model not found")
            )
            p = OllamaProvider("missing", "http://ollama:11434", max_attempts=3)
            with pytest.raises(LLMError, match="404"):
                await p.generate_structured([{"role": "user", "content": "x"}], None)
            assert route.call_count == 1
            await p.aclose()

    asyncio.run(run())
