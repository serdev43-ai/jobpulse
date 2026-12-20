/**
 * Data access for the UI. Live mode calls the FastAPI backend through a client typed from
 * openapi.json; demo mode (VITE_DEMO=1, GitHub Pages) reads a static snapshot written by the
 * `demo_export` asset into public/demo/. Pages call only these functions, so they do not know
 * which mode they run in.
 */
import createClient from "openapi-fetch";
import type { components, paths } from "./schema";
import { createSseParser } from "../lib/sse";

type S = components["schemas"];
export type SkillTrends = S["SkillTrends"];
export type Cooccurrence = S["Cooccurrence"];
export type SalaryBands = S["SalaryBands"];
export type ShareSeries = S["ShareSeries"];
export type SearchResult = S["SearchResult"];
export type VacancyHit = S["VacancyHit"];
export type AskResponse = S["AskResponse"];
export type AskRequest = S["AskRequest"];
export type Region = "ALL" | "UA" | "EU_REMOTE" | "OTHER";
export type Seniority = "intern" | "junior" | "middle" | "senior" | "lead";

export interface DemoMeta {
  generated_at: string;
  window_start: string | null;
  window_end: string | null;
  n_vacancies: number;
  search_examples: string[];
  ask_examples: string[];
}

export const DEMO = import.meta.env.VITE_DEMO === "1";
export const API_URL: string = import.meta.env.VITE_API_URL ?? "http://127.0.0.1:8010";

// Resolve fetch per call (not at import) so tests and polyfills can replace it.
const api = createClient<paths>({ baseUrl: API_URL, fetch: (req) => globalThis.fetch(req) });

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly retryAfter?: number,
  ) {
    super(message);
  }
}

function unreachable(e: unknown): ApiError {
  return new ApiError(
    `Cannot reach the API at ${API_URL} (${e instanceof Error ? e.message : String(e)}). ` +
      "Is `make api` running, and is this origin in API_CORS_ORIGINS?",
    0,
  );
}

async function unwrap<T>(
  call: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  let result: Awaited<typeof call>;
  try {
    result = await call;
  } catch (e) {
    throw unreachable(e);
  }
  const { data, error, response } = result;
  if (data !== undefined) return data;
  const retry = response.headers.get("Retry-After");
  const detail =
    typeof error === "object" && error !== null && "detail" in error
      ? String((error as { detail: unknown }).detail)
      : response.statusText;
  throw new ApiError(detail, response.status, retry ? Number(retry) : undefined);
}

const demoCache = new Map<string, Promise<unknown>>();
function demo<T>(file: string): Promise<T> {
  if (!demoCache.has(file)) {
    const url = `${import.meta.env.BASE_URL}demo/${file}`;
    demoCache.set(
      file,
      fetch(url).then((r) => {
        if (!r.ok) throw new ApiError(`demo file ${file} missing`, r.status);
        return r.json();
      }),
    );
  }
  return demoCache.get(file) as Promise<T>;
}

export function demoMeta(): Promise<DemoMeta> {
  return demo<DemoMeta>("meta.json");
}

export function skillTrends(region: Region, top = 15): Promise<SkillTrends> {
  if (DEMO) return demo<SkillTrends>(`trends_${region}.json`);
  return unwrap(api.GET("/trends/skills", { params: { query: { region, top, weeks: 8 } } }));
}

export async function cooccurrence(skill: string): Promise<Cooccurrence | null> {
  if (DEMO) {
    const all = await demo<Record<string, Cooccurrence>>("cooccurrence.json");
    return all[skill] ?? null;
  }
  try {
    return await unwrap(
      api.GET("/trends/cooccurrence", { params: { query: { skill, limit: 10 } } }),
    );
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) return null;
    throw e;
  }
}

export function salaries(): Promise<SalaryBands> {
  if (DEMO) return demo<SalaryBands>("salaries.json");
  return unwrap(api.GET("/salaries", {}));
}

export function juniorShare(): Promise<ShareSeries> {
  if (DEMO) return demo<ShareSeries>("junior_share.json");
  return unwrap(api.GET("/trends/junior-share", {}));
}

export function aiShare(): Promise<ShareSeries> {
  if (DEMO) return demo<ShareSeries>("ai_share.json");
  return unwrap(api.GET("/trends/ai-skills", {}));
}

export interface SearchParams {
  q: string;
  region: Region;
  seniority?: Seniority;
  limit: number;
  offset: number;
}

export async function searchVacancies(p: SearchParams): Promise<SearchResult> {
  if (DEMO) {
    const all = await demo<Record<string, SearchResult>>("search.json");
    const hit = all[p.q.trim().toLowerCase()];
    if (!hit) throw new ApiError("The static demo only has the example queries.", 404);
    return hit;
  }
  return unwrap(
    api.GET("/vacancies/search", {
      params: {
        query: {
          q: p.q,
          region: p.region,
          seniority: p.seniority ?? null,
          limit: p.limit,
          offset: p.offset,
        },
      },
    }),
  );
}

export type AskEvent =
  | { type: "retrieval"; retrieval: AskResponse["retrieval"] }
  | { type: "token"; text: string }
  | { type: "done"; result: Omit<AskResponse, "answer" | "retrieval"> };

/** POST /ask/stream and parse its Server-Sent Events (EventSource cannot POST). */
export async function askStream(
  body: AskRequest,
  onEvent: (e: AskEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  if (DEMO) {
    const all = await demo<Record<string, AskResponse>>("ask.json");
    const rec = all[body.question.trim()];
    if (!rec) throw new ApiError("The static demo only has the example questions.", 404);
    const { answer, retrieval, ...rest } = rec;
    onEvent({ type: "retrieval", retrieval });
    onEvent({ type: "token", text: answer });
    onEvent({ type: "done", result: rest });
    return;
  }
  let res: Response;
  try {
    res = await fetch(`${API_URL}/ask/stream`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal,
    });
  } catch (e) {
    if (signal?.aborted) throw e;
    throw unreachable(e);
  }
  if (!res.ok || !res.body) {
    const retry = res.headers.get("Retry-After");
    let detail = res.statusText;
    try {
      const j = (await res.json()) as { detail?: unknown };
      if (typeof j.detail === "string") detail = j.detail;
    } catch {
      /* keep statusText */
    }
    throw new ApiError(detail, res.status, retry ? Number(retry) : undefined);
  }
  let failed: string | null = null;
  const parse = createSseParser(({ event, data }) => {
    const d = JSON.parse(data) as Record<string, unknown>;
    if (event === "retrieval")
      onEvent({ type: "retrieval", retrieval: d.retrieval as AskResponse["retrieval"] });
    else if (event === "token") onEvent({ type: "token", text: String(d.text) });
    else if (event === "done")
      onEvent({ type: "done", result: d as Omit<AskResponse, "answer" | "retrieval"> });
    else if (event === "error") failed = String(d.message);
  });
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    parse(value);
  }
  if (failed) throw new ApiError(`answer failed: ${failed}`, 500);
}
