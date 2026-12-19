"""Text embedders. Default: BAAI/bge-m3 dense vectors via its official ONNX export.

Why ONNX instead of sentence-transformers: onnxruntime is a ~20 MB wheel, torch is hundreds of
MB (GBs with CUDA in Linux images) — the Dagster image and CI stay small, and the numbers are
the same model. The revision is pinned, only the `onnx/` folder is downloaded (MIT licence).

bge-m3 dense embedding = normalised [CLS] vector; no query/passage prefixes are needed.
"""

from __future__ import annotations

import hashlib
import os
from functools import cached_property
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import numpy.typing as npt

BGE_M3_REPO = "BAAI/bge-m3"
BGE_M3_REVISION = (
    "5617a9f61b028005a4858fdac845db406aefb181"  # pragma: allowlist secret (HF commit sha)
)
EMBED_DIM = 1024

Vectors = npt.NDArray[np.float32]


class Embedder(Protocol):
    model_id: str
    dim: int

    def embed(self, texts: list[str]) -> Vectors: ...


def _normalise(v: Vectors) -> Vectors:
    norms = np.linalg.norm(v, axis=1, keepdims=True)
    return (v / np.clip(norms, 1e-12, None)).astype(np.float32)


class BgeM3OnnxEmbedder:
    """bge-m3 on CPU. `max_length` caps tokens per text (chunks are ~350 tokens)."""

    dim = EMBED_DIM

    def __init__(
        self,
        cache_dir: str,
        *,
        max_length: int = 512,
        batch_size: int = 16,
        threads: int | None = None,
        local_only: bool = False,
    ) -> None:
        self.cache_dir = cache_dir
        self.max_length = max_length
        self.batch_size = batch_size
        self.threads = threads
        self.local_only = local_only
        self.model_id = f"{BGE_M3_REPO}@{BGE_M3_REVISION[:10]}:onnx"

    @cached_property
    def _model_dir(self) -> Path:
        from huggingface_hub import snapshot_download
        from huggingface_hub.utils import disable_progress_bars  # type: ignore[attr-defined]

        disable_progress_bars()
        kwargs: dict[str, Any] = {
            "revision": BGE_M3_REVISION,
            "allow_patterns": ["onnx/*"],
            "cache_dir": self.cache_dir,
        }
        try:  # cached → no network call at all
            path = snapshot_download(BGE_M3_REPO, local_files_only=True, **kwargs)
        except Exception:
            if self.local_only:
                raise
            path = snapshot_download(BGE_M3_REPO, **kwargs)  # one-time ~2.3 GB download
        return Path(path) / "onnx"

    @cached_property
    def _session(self) -> Any:
        import onnxruntime as ort

        opts = ort.SessionOptions()
        if self.threads:
            opts.intra_op_num_threads = self.threads
        return ort.InferenceSession(
            str(self._model_dir / "model.onnx"), opts, providers=["CPUExecutionProvider"]
        )

    @cached_property
    def _tokenizer(self) -> Any:
        from tokenizers import Tokenizer

        tok = Tokenizer.from_file(str(self._model_dir / "tokenizer.json"))
        tok.enable_truncation(max_length=self.max_length)
        tok.enable_padding(pad_id=1, pad_token="<pad>")  # noqa: S106  (XLM-R pad token)
        return tok

    def count_tokens(self, text: str) -> int:
        return len(self._tokenizer.encode(text).ids)

    def embed(self, texts: list[str]) -> Vectors:
        out: list[Vectors] = []
        for i in range(0, len(texts), self.batch_size):
            enc = self._tokenizer.encode_batch(texts[i : i + self.batch_size])
            ids = np.array([e.ids for e in enc], dtype=np.int64)
            mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
            _, sentence = self._session.run(None, {"input_ids": ids, "attention_mask": mask})
            out.append(np.asarray(sentence, dtype=np.float32))
        if not out:
            return np.zeros((0, self.dim), dtype=np.float32)
        return _normalise(np.vstack(out))


class HashingEmbedder:
    """Deterministic bag-of-words hashing vectors: for tests only, never for real search."""

    dim = EMBED_DIM
    model_id = "hashing-test-embedder"

    def embed(self, texts: list[str]) -> Vectors:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            for word in text.lower().split():
                h = int.from_bytes(hashlib.blake2b(word.encode(), digest_size=4).digest(), "big")
                out[row, h % self.dim] += 1.0
        return _normalise(out + 1e-6)


def text_key(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


class PrecomputedEmbedder:
    """Looks vectors up by text hash: the CI fixture ships bge-m3 vectors, not the model."""

    dim = EMBED_DIM

    def __init__(self, model_id: str, vectors: dict[str, Vectors]) -> None:
        self.model_id = model_id
        self._vectors = vectors

    @classmethod
    def from_npz(cls, path: str, model_id: str) -> PrecomputedEmbedder:
        with np.load(path) as data:
            vectors = {k: data[k].astype(np.float32) for k in data.files}
        return cls(model_id, vectors)

    def embed(self, texts: list[str]) -> Vectors:
        keys = [text_key(t) for t in texts]
        missing = [t[:60] for t, k in zip(texts, keys, strict=True) if k not in self._vectors]
        if missing:
            raise KeyError(f"no precomputed embedding for: {missing[:3]}")
        if not keys:
            return np.zeros((0, self.dim), dtype=np.float32)
        return _normalise(np.vstack([self._vectors[k] for k in keys]))


def build_embedder(provider: str, model: str, cache_dir: str, batch_size: int = 16) -> Embedder:
    if provider == "hashing":
        return HashingEmbedder()
    if provider in {"onnx", "local"} and model in {BGE_M3_REPO, "bge-m3"}:
        return BgeM3OnnxEmbedder(
            cache_dir, threads=int(os.environ.get("EMBED_THREADS", "0")) or None
        )
    raise ValueError(f"unsupported embedder {provider}:{model}")
