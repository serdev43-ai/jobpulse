import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError, askStream, DEMO, demoMeta, type AskResponse, type Region } from "../api/client";
import { Card, ErrorBox, RegionSelect } from "../components";
import { SOURCE_NAMES, splitCitations } from "../lib/format";
import { initialParam } from "../lib/route";

type Done = Omit<AskResponse, "answer" | "retrieval">;

export function Answer({ text, citations }: { text: string; citations: Done["citations"] }) {
  return (
    <div className="answer">
      {splitCitations(text).map((p, i) => {
        if (p.kind === "text") return <span key={i}>{p.text}</span>;
        if (p.kind === "stat")
          return (
            <span key={i} className="cite stat" title="Aggregate over the matching vacancies">
              [{p.label}]
            </span>
          );
        const c = citations.find((x) => x.n === p.n);
        return c ? (
          <a
            key={i}
            className="cite"
            href={c.url}
            target="_blank"
            rel="noopener noreferrer"
            title={c.title}
          >
            [{p.n}]
          </a>
        ) : (
          <span key={i} className="cite">
            [{p.n}]
          </span>
        );
      })}
    </div>
  );
}

export function AskPage() {
  const [linked] = useState(() => initialParam("q"));
  const [question, setQuestion] = useState(
    linked ?? "Which skills are most in demand for data engineers in Ukraine?",
  );
  const [region, setRegion] = useState<Region>("ALL");
  const [text, setText] = useState("");
  const [done, setDone] = useState<Done | null>(null);
  const [nRetrieved, setNRetrieved] = useState<number | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const abort = useRef<AbortController | null>(null);
  const meta = useQuery({ queryKey: ["meta"], queryFn: demoMeta, enabled: DEMO });

  const run = async (q: string) => {
    abort.current?.abort();
    const ctl = new AbortController();
    abort.current = ctl;
    setText("");
    setDone(null);
    setError(null);
    setNRetrieved(null);
    setBusy(true);
    try {
      await askStream(
        { question: q, region: region === "ALL" ? null : region },
        (e) => {
          if (e.type === "retrieval") setNRetrieved(e.retrieval.length);
          else if (e.type === "token") setText((t) => t + e.text);
          else setDone(e.result);
        },
        ctl.signal,
      );
    } catch (e) {
      if (!ctl.signal.aborted) setError(e);
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    // Deep link #/ask?q=...: start the stream once after mount; the timer is cleared if React
    // unmounts first (StrictMode), so the question is asked a single time.
    if (!linked || linked.trim().length < 3) return;
    const timer = setTimeout(() => void run(linked.trim()), 0);
    return () => {
      clearTimeout(timer);
      abort.current?.abort();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- run once per deep link
  }, [linked]);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (question.trim().length >= 3) void run(question.trim());
  };

  return (
    <>
      <form className="filters" onSubmit={submit}>
        <label className="field grow">
          Question
          <input value={question} onChange={(e) => setQuestion(e.target.value)} maxLength={500} />
        </label>
        {!DEMO && <RegionSelect value={region} onChange={setRegion} />}
        <button type="submit" disabled={busy}>
          {busy ? "Answering…" : "Ask"}
        </button>
      </form>
      {DEMO && meta.data && (
        <p className="examples">
          Static demo, recorded answers:{" "}
          {meta.data.ask_examples.map((q) => (
            <button
              key={q}
              type="button"
              className="chip"
              onClick={() => (setQuestion(q), void run(q))}
            >
              {q}
            </button>
          ))}
        </p>
      )}
      <Card
        title="Answer"
        note="Built only from retrieved vacancies and aggregates. [n] links to the vacancy, [S1] is the aggregate."
      >
        {error != null && (
          <ErrorBox
            error={
              error instanceof ApiError && error.status === 429
                ? `Too many questions, try again in ${error.retryAfter ?? 60} s.`
                : error
            }
          />
        )}
        {nRetrieved != null && !done && <p className="muted">Retrieved {nRetrieved} passages…</p>}
        {text && <Answer text={text} citations={done?.citations ?? []} />}
        {done && (
          <>
            <h3>Sources</h3>
            <ol className="sources">
              {done.citations.map((c) => (
                <li key={c.n} value={c.n}>
                  <a href={c.url} target="_blank" rel="noopener noreferrer">
                    {c.title}
                  </a>{" "}
                  <span className="meta">
                    {c.company ?? ""} · {c.published_at.slice(0, 10)} · via{" "}
                    {SOURCE_NAMES[c.source] ?? c.source}
                  </span>
                </li>
              ))}
            </ol>
            <p className="meta small">
              {String(done.citation_check.grounded) === "true"
                ? "Every claim cited"
                : "Some sentences uncited"}{" "}
              · {done.provider} / {done.model_id} · prompt {done.prompt_version} · {done.latency_ms}{" "}
              ms
            </p>
          </>
        )}
      </Card>
    </>
  );
}
