import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { Answer } from "./AskPage";
import { SearchPage } from "./SearchPage";

function wrap(ui: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

const hit = {
  vacancy_id: "v1",
  title: "Data Engineer (dbt)",
  company: "Acme",
  url: "https://jobs.dou.ua/companies/acme/vacancies/1/",
  source: "dou",
  region: "UA",
  published_at: "2026-12-10",
  section: "requirements",
  snippet: "dbt, Snowflake, Airflow",
  score: 0.03,
  fulltext_rank: 1,
  vector_rank: 2,
};

afterEach(() => vi.unstubAllGlobals());

describe("SearchPage", () => {
  it("queries the API and renders attributed results", async () => {
    const fetchMock = vi.fn(async (req: Request) => {
      expect(req.url).toContain("/vacancies/search?");
      expect(new URL(req.url).searchParams.get("q")).toBe("dbt Snowflake");
      return new Response(
        JSON.stringify({ query: "dbt Snowflake", total_returned: 1, offset: 0, items: [hit] }),
        {
          headers: { "Content-Type": "application/json" },
        },
      );
    });
    vi.stubGlobal("fetch", fetchMock);
    wrap(<SearchPage />);
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    const link = await screen.findByRole("link", { name: "Data Engineer (dbt)" });
    expect(link).toHaveAttribute("href", hit.url);
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.getByText(/via DOU/)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("shows API errors", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ detail: "db down" }), { status: 503 })),
    );
    wrap(<SearchPage />);
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("db down");
  });
});

describe("unreachable API", () => {
  it("explains how to start the backend", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new TypeError("Failed to fetch");
      }),
    );
    wrap(<SearchPage />);
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/Cannot reach the API.*make api/);
  });
});

describe("Answer", () => {
  it("links vacancy citations and leaves stats markers unlinked", () => {
    render(
      <Answer
        text="SQL 60 (80%) [S1]. Example [1]."
        citations={[{ ...hit, n: 1, published_at: "2026-12-10" }]}
      />,
    );
    expect(screen.getByRole("link", { name: "[1]" })).toHaveAttribute("href", hit.url);
    expect(screen.getByText("[S1]").tagName).toBe("SPAN");
  });
});
