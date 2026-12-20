import { useQuery } from "@tanstack/react-query";
import { salaries } from "../api/client";
import { Card, ErrorBox, Loading } from "../components";
import { fmtUsd } from "../lib/format";

/** Table with inline p25–p75 range bars and a median tick: exact numbers stay readable. */
export function SalariesPage() {
  const q = useQuery({ queryKey: ["salaries"], queryFn: salaries });
  const bands = q.data?.bands ?? [];
  const max = Math.max(1, ...bands.map((b) => b.p75));
  return (
    <Card
      title="Salary bands"
      note={q.data && `${q.data.note} Only vacancies that publish a salary.`}
    >
      {q.isPending && <Loading what="salaries" />}
      {q.error && <ErrorBox error={q.error} />}
      {q.data && bands.length === 0 && (
        <p className="muted">No group has at least {q.data.min_n} vacancies with a salary yet.</p>
      )}
      {bands.length > 0 && (
        <table className="salary">
          <thead>
            <tr>
              <th>Seniority</th>
              <th>Skill</th>
              <th>n</th>
              <th>p25</th>
              <th>Median</th>
              <th>p75</th>
              <th className="rangecol">Range (p25–p75, tick = median)</th>
            </tr>
          </thead>
          <tbody>
            {bands.map((b) => (
              <tr key={`${b.seniority}-${b.skill_id}`}>
                <td>{b.seniority === "all" ? "all" : b.seniority}</td>
                <td>{b.skill}</td>
                <td>{b.n}</td>
                <td>{fmtUsd(b.p25)}</td>
                <td>
                  <strong>{fmtUsd(b.median)}</strong>
                </td>
                <td>{fmtUsd(b.p75)}</td>
                <td className="rangecol" aria-hidden="true">
                  <div className="range">
                    <span
                      className="range-bar"
                      style={{
                        left: `${(b.p25 / max) * 100}%`,
                        width: `${((b.p75 - b.p25) / max) * 100}%`,
                      }}
                    />
                    <span className="range-median" style={{ left: `${(b.median / max) * 100}%` }} />
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}
