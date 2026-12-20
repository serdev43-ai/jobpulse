import { useQuery, keepPreviousData } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import {
  DEMO,
  demoMeta,
  searchVacancies,
  type Region,
  type Seniority,
  type VacancyHit,
} from "../api/client";
import { Card, ErrorBox, Loading, RegionSelect, SenioritySelect } from "../components";
import { REGION_NAMES, SOURCE_NAMES } from "../lib/format";
import { initialParam } from "../lib/route";

const PAGE = 10;

export function VacancyCard({ hit }: { hit: VacancyHit }) {
  return (
    <article className="hit">
      <h3>
        <a href={hit.url} target="_blank" rel="noopener noreferrer">
          {hit.title}
        </a>
      </h3>
      <p className="meta">
        {hit.company ?? "Company not given"} · {REGION_NAMES[hit.region] ?? hit.region} ·{" "}
        {hit.published_at} · via {SOURCE_NAMES[hit.source] ?? hit.source}
      </p>
      <p className="snippet">{hit.snippet}</p>
      <p className="meta small">
        matched in {hit.section}
        {hit.fulltext_rank != null && ` · keyword rank ${hit.fulltext_rank}`}
        {hit.vector_rank != null && ` · semantic rank ${hit.vector_rank}`}
      </p>
    </article>
  );
}

export function SearchPage() {
  const linked = initialParam("q");
  const [draft, setDraft] = useState(linked ?? "dbt Snowflake");
  const [region, setRegion] = useState<Region>("ALL");
  const [seniority, setSeniority] = useState<Seniority | "">("");
  const [query, setQuery] = useState<{ q: string; page: number } | null>(
    linked && linked.trim().length >= 2 ? { q: linked.trim(), page: 0 } : null,
  );
  const meta = useQuery({ queryKey: ["meta"], queryFn: demoMeta, enabled: DEMO });

  const result = useQuery({
    queryKey: ["search", query, region, seniority],
    queryFn: () =>
      searchVacancies({
        q: query?.q ?? "",
        region,
        seniority: seniority || undefined,
        limit: PAGE,
        offset: (query?.page ?? 0) * PAGE,
      }),
    enabled: !!query,
    placeholderData: keepPreviousData,
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (draft.trim().length >= 2) setQuery({ q: draft.trim(), page: 0 });
  };

  return (
    <>
      <form className="filters" onSubmit={submit} role="search">
        <label className="field grow">
          Search vacancies
          <input
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder="e.g. Airflow Kafka, LLM RAG, junior analyst"
            minLength={2}
            maxLength={200}
          />
        </label>
        {!DEMO && <RegionSelect value={region} onChange={setRegion} />}
        {!DEMO && <SenioritySelect value={seniority} onChange={setSeniority} />}
        <button type="submit">Search</button>
      </form>
      {DEMO && meta.data && (
        <p className="examples">
          Static demo, example queries:{" "}
          {meta.data.search_examples.map((q) => (
            <button
              key={q}
              type="button"
              className="chip"
              onClick={() => (setDraft(q), setQuery({ q, page: 0 }))}
            >
              {q}
            </button>
          ))}
        </p>
      )}
      <Card
        title="Results"
        note="Hybrid search: keyword and semantic ranks fused (RRF), best passage per vacancy."
      >
        {!query && <p className="muted">Enter a query.</p>}
        {result.isFetching && <Loading what="results" />}
        {result.error && <ErrorBox error={result.error} />}
        {result.data?.items.length === 0 && <p className="muted">Nothing found.</p>}
        {result.data?.items.map((hit) => (
          <VacancyCard key={hit.vacancy_id} hit={hit} />
        ))}
        {query && result.data && !DEMO && (
          <div className="pager">
            <button
              disabled={query.page === 0}
              onClick={() => setQuery({ ...query, page: query.page - 1 })}
            >
              Previous
            </button>
            <span>Page {query.page + 1}</span>
            <button
              disabled={result.data.total_returned < PAGE}
              onClick={() => setQuery({ ...query, page: query.page + 1 })}
            >
              Next
            </button>
          </div>
        )}
      </Card>
    </>
  );
}
