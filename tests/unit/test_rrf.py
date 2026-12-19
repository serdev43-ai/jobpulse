import pytest

from jobpulse.retrieval.hybrid import rrf_fuse

pytestmark = pytest.mark.unit


def test_rrf_scores_are_sum_of_reciprocal_ranks() -> None:
    hits = rrf_fuse(
        {
            "fulltext": [("a", "v1", 1), ("b", "v2", 2)],
            "vector": [("b", "v2", 1), ("c", "v3", 2)],
        },
        k=60,
        top_k=10,
    )
    scores = {h.chunk_id: h.score for h in hits}
    assert scores["b"] == pytest.approx(1 / 62 + 1 / 61)
    assert scores["a"] == pytest.approx(1 / 61)
    assert scores["c"] == pytest.approx(1 / 62)
    assert [h.chunk_id for h in hits] == ["b", "a", "c"]  # found by both beats rank-1 in one
    b = hits[0]
    assert (b.ft_rank, b.vec_rank) == (2, 1)


def test_rrf_ties_break_by_chunk_id_and_k_matters() -> None:
    hits = rrf_fuse({"fulltext": [("z", "v1", 1)], "vector": [("a", "v2", 1)]}, top_k=5)
    assert [h.chunk_id for h in hits] == ["a", "z"]
    # small k: one retriever's rank 1 beats a chunk ranked 3rd by both; large k: the reverse
    lists = {
        "fulltext": [("x", "v1", 1), ("y", "v2", 3)],
        "vector": [("w", "v3", 1), ("q", "v4", 2), ("y", "v2", 3)],
    }
    assert rrf_fuse(lists, k=1, top_k=1)[0].chunk_id in {"x", "w"}
    assert rrf_fuse(lists, k=60, top_k=1)[0].chunk_id == "y"


def test_rrf_limits_chunks_per_vacancy_and_top_k() -> None:
    ranked = {"vector": [(f"c{i}", "same", i + 1) for i in range(5)] + [("d", "other", 6)]}
    hits = rrf_fuse(ranked, max_per_vacancy=2, top_k=3)
    assert [h.chunk_id for h in hits] == ["c0", "c1", "d"]


def test_rrf_empty() -> None:
    assert rrf_fuse({"fulltext": [], "vector": []}) == []
