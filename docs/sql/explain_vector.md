# EXPLAIN ANALYZE — vector query

Generated 2026-12-19 by `scripts/explain_vector.py` on the dev database:
630 embedded chunks, query "junior data engineer remote EU", `hnsw.ef_search = 80`, top 50.

**Reading it.** At a few hundred rows the planner correctly prefers an exact sequential scan +
top-N sort over the HNSW index: reading every vector is cheaper than walking the graph, and the
result is exact. The index takes over as the table grows (or when sequential scans are priced
out, second plan). Our query shape — `ORDER BY embedding <=> $1 LIMIT n` directly on
`core.chunks`, joins only when a filter needs them — is the shape the index can serve.

## 1. Unfiltered, planner's choice

```text
Sort (actual time=3.219..3.220 rows=50 loops=1)
  Sort Key: vec.rank
  Sort Method: quicksort  Memory: 33kB
  ->  Subquery Scan on vec (actual time=3.199..3.208 rows=50 loops=1)
        ->  WindowAgg (actual time=3.198..3.205 rows=50 loops=1)
              ->  Sort (actual time=3.194..3.196 rows=50 loops=1)
                    Sort Key: ((c.embedding <=> '[…1024 floats…]'::vector)), c.chunk_id
                    Sort Method: quicksort  Memory: 34kB
                    ->  Subquery Scan on c (actual time=3.100..3.179 rows=50 loops=1)
                          ->  Limit (actual time=3.094..3.098 rows=50 loops=1)
                                ->  Sort (actual time=3.093..3.095 rows=50 loops=1)
                                      Sort Key: ((c_1.embedding <=> '[…1024 floats…]'::vector))
                                      Sort Method: top-N heapsort  Memory: 46kB
                                      ->  Seq Scan on chunks c_1 (actual time=0.049..3.004 rows=630 loops=1)
                                            Filter: (embed_model_id = 'BAAI/bge-m3@5617a9f61b:onnx'::text)
Planning Time: 0.226 ms
Execution Time: 3.266 ms
```

## 2. Unfiltered, `enable_seqscan = off` — the HNSW plan

```text
Sort (actual time=1.669..1.671 rows=50 loops=1)
  Sort Key: vec.rank
  Sort Method: quicksort  Memory: 33kB
  ->  Subquery Scan on vec (actual time=1.656..1.665 rows=50 loops=1)
        ->  WindowAgg (actual time=1.656..1.662 rows=50 loops=1)
              ->  Sort (actual time=1.653..1.654 rows=50 loops=1)
                    Sort Key: ((c.embedding <=> '[…1024 floats…]'::vector)), c.chunk_id
                    Sort Method: quicksort  Memory: 34kB
                    ->  Subquery Scan on c (actual time=1.460..1.646 rows=50 loops=1)
                          ->  Limit (actual time=1.455..1.573 rows=50 loops=1)
                                ->  Index Scan using chunks_embedding_hnsw_idx on chunks c_1 (actual time=1.455..1.570 rows=50 loops=1)
                                      Order By: (embedding <=> '[…1024 floats…]'::vector)
                                      Filter: (embed_model_id = 'BAAI/bge-m3@5617a9f61b:onnx'::text)
Planning Time: 0.063 ms
Execution Time: 1.683 ms
```

## 3. Filter `region = EU_REMOTE`, `hnsw.iterative_scan = relaxed_order`

```text
Sort (actual time=0.933..0.935 rows=50 loops=1)
  Sort Key: vec.rank
  Sort Method: quicksort  Memory: 33kB
  ->  Subquery Scan on vec (actual time=0.920..0.929 rows=50 loops=1)
        ->  WindowAgg (actual time=0.919..0.927 rows=50 loops=1)
              ->  Sort (actual time=0.917..0.919 rows=50 loops=1)
                    Sort Key: ((c.embedding <=> '[…1024 floats…]'::vector)), c.chunk_id
                    Sort Method: quicksort  Memory: 34kB
                    ->  Subquery Scan on c (actual time=0.842..0.913 rows=50 loops=1)
                          ->  Limit (actual time=0.840..0.844 rows=50 loops=1)
                                ->  Sort (actual time=0.839..0.841 rows=50 loops=1)
                                      Sort Key: ((c_1.embedding <=> '[…1024 floats…]'::vector))
                                      Sort Method: top-N heapsort  Memory: 47kB
                                      ->  Hash Join (actual time=0.080..0.810 rows=226 loops=1)
                                            Hash Cond: (c_1.vacancy_id = v.vacancy_id)
                                            ->  Seq Scan on chunks c_1 (actual time=0.003..0.225 rows=630 loops=1)
                                                  Filter: (embed_model_id = 'BAAI/bge-m3@5617a9f61b:onnx'::text)
                                            ->  Hash (actual time=0.068..0.069 rows=46 loops=1)
                                                  Buckets: 1024  Batches: 1  Memory Usage: 13kB
                                                  ->  Seq Scan on vacancies v (actual time=0.002..0.064 rows=46 loops=1)
                                                        Filter: (region = 'EU_REMOTE'::text)
                                                        Rows Removed by Filter: 77
Planning Time: 0.391 ms
Execution Time: 0.951 ms
```
