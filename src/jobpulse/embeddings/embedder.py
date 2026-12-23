"""Text embedders. Default: BAAI/bge-m3 dense vectors via its official ONNX export.

Why ONNX instead of sentence-transformers: onnxruntime is a ~20 MB wheel, torch is hundreds of
MB (GBs with CUDA in Linux images) — the Dagster image and CI stay small, and the numbers are
the same model. The revision is pinned, only the `onnx/` folder is downloaded (MIT licence).

bge-m3 dense embedding = normalised [CLS] vector; no query/passage prefixes are needed.
intfloat/multilingual-e5-large (benchmark challenger, ADR 0007) = mean-pooled last hidden state
with "query: " / "passage: " prefixes, as its model card requires. `embed` embeds documents,
`embed_query` embeds search queries; for bge-m3 they are the same call.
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
E5_REPO = "intfloat/multilingual-e5-large"
E5_REVISION = "3d7cfbdacd47fdda877c5cd8a79fbcc4f2a574f3"  # pragma: allowlist secret (HF commit sha)
EMBED_DIM = 1024

Vectors = npt.NDArray[np.float32]


class Embedder(Protocol):
    model_id: str
    dim: int

    def embed(self, texts: list[str]) -> Vectors: ...

    def embed_query(self, texts: list[str]) -> Vectors: ...


def _normalise(v: Vectors) -> Vectors:
    norms = np.linalg.norm(v, axis=1, keepdims=True)
    return (v / np.clip(norms, 1e-12, None)).astype(np.float32)


class _OnnxEmbedder:
    """An XLM-R based encoder exported to ONNX, on CPU. `max_length` caps tokens per text."""

    dim = EMBED_DIM
    repo = ""
    revision = ""
    files: tuple[str, ...] = ("onnx/*",)
    query_prefix = ""
    passage_prefix = ""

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
        self.model_id = f"{self.repo}@{self.revision[:10]}:onnx"

    @cached_property
    def _model_dir(self) -> Path:
        from huggingface_hub import snapshot_download
        from huggingface_hub.utils import disable_progress_bars  # type: ignore[attr-defined]

        disable_progress_bars()
        kwargs: dict[str, Any] = {
            "revision": self.revision,
            "allow_patterns": list(self.files),
            "cache_dir": self.cache_dir,
        }
        try:  # cached → no network call at all
            path = snapshot_download(self.repo, local_files_only=True, **kwargs)
        except Exception:
            if self.local_only:
                raise
            path = snapshot_download(self.repo, **kwargs)  # one-time ~2.3 GB download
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

    def _pool(self, outputs: list[Any], mask: npt.NDArray[np.int64]) -> Vectors:
        raise NotImplementedError

    def _run(self, texts: list[str]) -> Vectors:
        out: list[Vectors] = []
        for i in range(0, len(texts), self.batch_size):
            enc = self._tokenizer.encode_batch(texts[i : i + self.batch_size])
            ids = np.array([e.ids for e in enc], dtype=np.int64)
            mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
            outputs = self._session.run(None, {"input_ids": ids, "attention_mask": mask})
            out.append(self._pool(outputs, mask))
        if not out:
            return np.zeros((0, self.dim), dtype=np.float32)
        return _normalise(np.vstack(out))

    def embed(self, texts: list[str]) -> Vectors:
        return self._run([self.passage_prefix + t for t in texts])

    def embed_query(self, texts: list[str]) -> Vectors:
        return self._run([self.query_prefix + t for t in texts])


class BgeM3OnnxEmbedder(_OnnxEmbedder):
    """bge-m3: the export's second output is the [CLS] `sentence_embedding`."""

    repo = BGE_M3_REPO
    revision = BGE_M3_REVISION

    def _pool(self, outputs: list[Any], mask: npt.NDArray[np.int64]) -> Vectors:
        return np.asarray(outputs[1], dtype=np.float32)


class E5LargeOnnxEmbedder(_OnnxEmbedder):
    """multilingual-e5-large: average of token states under the attention mask, prefixed text."""

    repo = E5_REPO
    revision = E5_REVISION
    files = (
        "onnx/model.onnx",
        "onnx/model.onnx_data",
        "onnx/config.json",
        "onnx/tokenizer.json",
        "onnx/tokenizer_config.json",
        "onnx/special_tokens_map.json",
    )
    query_prefix = "query: "
    passage_prefix = "passage: "

    def _pool(self, outputs: list[Any], mask: npt.NDArray[np.int64]) -> Vectors:
        hidden = np.asarray(outputs[0], dtype=np.float32)
        m = mask[:, :, None].astype(np.float32)
        return (hidden * m).sum(axis=1) / np.clip(m.sum(axis=1), 1e-9, None)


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

    def embed_query(self, texts: list[str]) -> Vectors:
        return self.embed(texts)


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

    def embed_query(self, texts: list[str]) -> Vectors:
        return self.embed(texts)


def precompute_queries(model: Embedder, queries: list[str]) -> PrecomputedEmbedder:
    """Embed a known list of queries up front so the caller can drop the 2.3 GB model before an
    LLM loads: both together do not fit next to other work on a 24 GB laptop."""
    vectors = model.embed_query(queries)
    by_key = {text_key(q): v for q, v in zip(queries, vectors, strict=True)}
    return PrecomputedEmbedder(model.model_id, by_key)


def _threads() -> int | None:
    return int(os.environ.get("EMBED_THREADS", "0")) or None


def build_embedder(provider: str, model: str, cache_dir: str, batch_size: int = 16) -> Embedder:
    if provider == "hashing":
        return HashingEmbedder()
    if provider in {"onnx", "local"} and model in {BGE_M3_REPO, "bge-m3"}:
        return BgeM3OnnxEmbedder(cache_dir, batch_size=batch_size, threads=_threads())
    if provider in {"onnx", "local"} and model in {E5_REPO, "multilingual-e5-large", "e5"}:
        return E5LargeOnnxEmbedder(cache_dir, batch_size=batch_size, threads=_threads())
    raise ValueError(f"unsupported embedder {provider}:{model}")
