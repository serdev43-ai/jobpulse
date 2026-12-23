import { useQuery } from "@tanstack/react-query";
import { lazy, Suspense } from "react";
import { DEMO, demoMeta } from "./api/client";
import { fmtWeek } from "./lib/format";
import { PAGES, usePage, type Page } from "./lib/route";
import { AskPage } from "./pages/AskPage";
import { SalariesPage } from "./pages/SalariesPage";
import { SearchPage } from "./pages/SearchPage";

// Recharts is most of the bundle and only the Trends page needs it.
const TrendsPage = lazy(() =>
  import("./pages/TrendsPage").then((m) => ({ default: m.TrendsPage })),
);

const REPO_URL = "https://github.com/serdev43-ai/jobpulse";

const TITLES: Record<Page, string> = {
  trends: "Trends",
  salaries: "Salaries",
  search: "Search",
  ask: "Ask",
};

export function App() {
  const page = usePage();
  const meta = useQuery({ queryKey: ["meta"], queryFn: demoMeta, enabled: DEMO });
  return (
    <div className="app viz-root">
      <header>
        <div className="brand">
          <strong>jobpulse</strong>
          <span className="muted">Data &amp; AI job market · Ukraine and EU-remote</span>
        </div>
        <nav aria-label="Pages">
          {PAGES.map((p) => (
            <a key={p} href={`#/${p}`} aria-current={p === page ? "page" : undefined}>
              {TITLES[p]}
            </a>
          ))}
          <a className="repo-link" href={REPO_URL}>
            Code on GitHub
          </a>
        </nav>
      </header>
      {DEMO && (
        <p className="banner">
          Static demo: snapshot
          {meta.data
            ? ` of ${meta.data.n_vacancies} vacancies, weeks of ${fmtWeek(meta.data.window_start ?? "")} – ${fmtWeek(meta.data.window_end ?? "")}, exported ${meta.data.generated_at.slice(0, 10)}`
            : ""}
          . Search and Ask show recorded results for example queries; run the project locally for
          the live API.
        </p>
      )}
      <main>
        {page === "trends" && (
          <Suspense fallback={<p className="muted">Loading charts…</p>}>
            <TrendsPage />
          </Suspense>
        )}
        {page === "salaries" && <SalariesPage />}
        {page === "search" && <SearchPage />}
        {page === "ask" && <AskPage />}
      </main>
      <footer>
        Vacancies from the public feeds of <a href="https://dou.ua/">DOU</a>,{" "}
        <a href="https://djinni.co/">Djinni</a>, <a href="https://himalayas.app/">Himalayas</a>,{" "}
        <a href="https://www.arbeitnow.com/">Arbeitnow</a> and{" "}
        <a href="https://remoteok.com/">Remote OK</a>. Every result links to the original posting;
        contact details are removed and snippets are at most 300 characters. Small sample: read the
        numbers as indicative.
      </footer>
    </div>
  );
}
