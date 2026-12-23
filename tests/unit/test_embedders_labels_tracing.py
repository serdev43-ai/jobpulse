"""E5 pooling / prefixes (with a fake ONNX session) and who-labelled bookkeeping."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from jobpulse.embeddings.embedder import (
    BgeM3OnnxEmbedder,
    E5LargeOnnxEmbedder,
    HashingEmbedder,
    build_embedder,
)
from jobpulse.evaluation.extraction_eval import to_markdown
from jobpulse.evaluation.labels import confirmed, gold

pytestmark = pytest.mark.unit


class _Enc:
    def __init__(self, ids: list[int], mask: list[int]) -> None:
        self.ids, self.attention_mask = ids, mask


class _FakeTokenizer:
    """Token count = word count; records what text the model saw."""

    def __init__(self) -> None:
        self.seen: list[str] = []

    def encode_batch(self, texts: list[str]) -> list[_Enc]:
        self.seen.extend(texts)
        width = max(len(t.split()) for t in texts)
        return [
            _Enc(
                [5] * len(t.split()) + [1] * (width - len(t.split())),
                [1] * len(t.split()) + [0] * (width - len(t.split())),
            )
            for t in texts
        ]


class _FakeSession:
    """last_hidden_state: token i of every row = [i+1, 0, ...]; padding rows are huge."""

    def run(self, _: Any, feeds: dict[str, np.ndarray]) -> list[np.ndarray]:
        b, n = feeds["input_ids"].shape
        hidden = np.zeros((b, n, 1024), dtype=np.float32)
        for i in range(n):
            hidden[:, i, 0] = i + 1
        hidden[feeds["attention_mask"] == 0] = 1000.0
        sentence = np.ones((b, 1024), dtype=np.float32)
        return [hidden, sentence]


def _wire(emb: Any) -> _FakeTokenizer:
    tok = _FakeTokenizer()
    emb.__dict__["_tokenizer"] = tok
    emb.__dict__["_session"] = _FakeSession()
    return tok


def test_e5_prefixes_queries_and_passages() -> None:
    emb = E5LargeOnnxEmbedder("unused")
    tok = _wire(emb)
    emb.embed(["a b"])
    emb.embed_query(["c"])
    assert tok.seen == ["passage: a b", "query: c"]


def test_e5_mean_pooling_ignores_padding() -> None:
    emb = E5LargeOnnxEmbedder("unused")
    _wire(emb)
    # "passage: x" = 2 tokens, padded to 4 by the longer row; padding states are 1000.
    v = emb._run(["x y", "x y z w"])
    assert v.shape == (2, 1024)
    np.testing.assert_allclose(np.linalg.norm(v, axis=1), 1.0, rtol=1e-6)
    assert v[0, 0] == pytest.approx(1.0)  # only dimension 0 is non-zero → unit after normalising


def test_bge_uses_sentence_output_and_no_prefix() -> None:
    emb = BgeM3OnnxEmbedder("unused")
    tok = _wire(emb)
    v = emb.embed_query(["hello"])
    assert tok.seen == ["hello"]
    np.testing.assert_allclose(v[0], np.ones(1024) / np.sqrt(1024), rtol=1e-6)


def test_build_embedder_knows_both_models() -> None:
    assert isinstance(build_embedder("onnx", "BAAI/bge-m3", "x"), BgeM3OnnxEmbedder)
    assert isinstance(
        build_embedder("onnx", "intfloat/multilingual-e5-large", "x"), E5LargeOnnxEmbedder
    )
    h = HashingEmbedder()
    np.testing.assert_array_equal(h.embed(["a b"]), h.embed_query(["a b"]))
    with pytest.raises(ValueError, match="unsupported"):
        build_embedder("onnx", "nope", "x")


def test_gold_counts_assistant_and_human_but_confirmed_is_human_only() -> None:
    items = [
        {"label": {"skills": []}, "labeled_by": "human", "confirmed_at": "t"},
        {"label": {"skills": []}, "labeled_by": "assistant", "confirmed_at": "t"},
        {"label": None, "labeled_by": None, "confirmed_at": None},
        {"label": {"skills": []}, "labeled_by": "model", "confirmed_at": "t"},
    ]
    assert len(gold(items)) == 2
    assert len(confirmed(items)) == 1


def test_markdown_says_who_labelled() -> None:
    metrics = {
        "n": 2,
        "accuracy": dict.fromkeys(
            ("seniority", "english_level", "remote_policy", "domain", "salary_currency"), 1.0
        ),
        "salary_exact": 1.0,
        "salary_within_10pct": 1.0,
        "skills": {"precision": 1.0, "recall": 0.5, "f1": 0.667},
        "skills_taxonomy": {"precision": 1.0, "recall": 1.0, "f1": 1.0},
    }
    md = to_markdown(
        {
            "n_labels": 2,
            "labeled_by": {"assistant": 2},
            "generated_at": "now",
            "results": {"m | p": metrics},
        }
    )
    assert "(assistant: 2)" in md
    assert "not yet reviewed by the owner" in md


def test_tracer_without_keys_is_a_noop() -> None:
    from jobpulse.config import Settings
    from jobpulse.obs.tracing import build_tracer

    tracer = build_tracer(Settings(langfuse_public_key=None, langfuse_secret_key=None))
    assert not tracer.enabled
    with tracer.span("anything", input={"q": "x"}) as span:
        span.update(output="ignored")
        assert span.trace_id is None
    tracer.score(None, "faithfulness", 1.0)
    tracer.flush()


def test_trace_mask_redacts_and_truncates() -> None:
    from jobpulse.obs.tracing import MAX_CHARS, mask

    out = mask(data={"q": "mail jobs@acme.io", "n": 3, "msgs": [{"c": "x" * (MAX_CHARS + 50)}]})
    assert out["q"] == "mail [EMAIL]"
    assert out["n"] == 3
    assert len(out["msgs"][0]["c"]) == MAX_CHARS + 1
