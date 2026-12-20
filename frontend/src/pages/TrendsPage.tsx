import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { aiShare, cooccurrence, juniorShare, skillTrends, type Region } from "../api/client";
import { Card, ErrorBox, Loading, RegionSelect } from "../components";
import { fmtPct, fmtPp, fmtWeek } from "../lib/format";

/** Monday that starts the 4-week window ending with the week of `end`. */
function fourWeeksBefore(end: string | null | undefined): string {
  if (!end) return "";
  const d = new Date(`${end}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() - 21);
  return d.toISOString().slice(0, 10);
}

const AXIS = { fontSize: 12, fill: "var(--text-secondary)" };

export function TrendsPage() {
  const [region, setRegion] = useState<Region>("ALL");
  const [picked, setPicked] = useState<string | null>(null);
  const trends = useQuery({ queryKey: ["trends", region], queryFn: () => skillTrends(region) });
  const skills = trends.data?.skills ?? [];
  const selected = skills.find((s) => s.skill_id === picked) ?? skills[0];
  const co = useQuery({
    queryKey: ["cooc", selected?.skill_id],
    queryFn: () => cooccurrence(selected?.skill_id ?? ""),
    enabled: !!selected,
  });
  const junior = useQuery({ queryKey: ["junior"], queryFn: juniorShare });
  const ai = useQuery({ queryKey: ["ai"], queryFn: aiShare });

  const shares = (junior.data?.points ?? [])
    .filter((p) => p.region === region)
    .map((p) => ({
      week: p.week,
      junior: p.share,
      ai: ai.data?.points.find((a) => a.region === region && a.week === p.week)?.share ?? null,
      total: p.total_vacancies,
    }));

  return (
    <>
      <div className="filters">
        <RegionSelect value={region} onChange={(r) => (setRegion(r), setPicked(null))} />
      </div>
      <Card
        title="Most requested skills, last 4 weeks"
        note={
          trends.data &&
          `${trends.data.total_vacancies_last_4w} vacancies in the 4 weeks starting ${fmtWeek(
            fourWeeksBefore(trends.data.window_end),
          )} (through the week of ${fmtWeek(trends.data.window_end ?? "")}). Click a bar for its trend and related skills.`
        }
      >
        {trends.isPending && <Loading what="skills" />}
        {trends.error && <ErrorBox error={trends.error} />}
        {skills.length > 0 && (
          <ResponsiveContainer width="100%" height={Math.max(240, skills.length * 26)}>
            <BarChart data={skills} layout="vertical" margin={{ left: 8, right: 32 }}>
              <CartesianGrid horizontal={false} stroke="var(--grid)" />
              <XAxis type="number" tick={AXIS} allowDecimals={false} />
              <YAxis type="category" dataKey="skill" width={130} tick={AXIS} />
              <Tooltip
                cursor={{ fill: "var(--hover)" }}
                formatter={(v, _n, item) => [
                  `${String(v)} vacancies (${fmtPct(item.payload.share_last_4w)}), ${fmtPp(item.payload.share_change_pp)} vs prior 4 weeks`,
                  item.payload.skill,
                ]}
              />
              <Bar
                dataKey="n_last_4w"
                name="Vacancies"
                fill="var(--series-1)"
                radius={[0, 4, 4, 0]}
                barSize={14}
                cursor="pointer"
                onClick={(d) => setPicked((d.payload as { skill_id: string }).skill_id)}
                label={{ position: "right", fontSize: 11, fill: "var(--text-secondary)" }}
              />
            </BarChart>
          </ResponsiveContainer>
        )}
        <details>
          <summary>Table</summary>
          <table>
            <thead>
              <tr>
                <th>Skill</th>
                <th>Vacancies (4 w)</th>
                <th>Share</th>
                <th>Change</th>
              </tr>
            </thead>
            <tbody>
              {skills.map((s) => (
                <tr key={s.skill_id}>
                  <td>{s.skill}</td>
                  <td>{s.n_last_4w}</td>
                  <td>{fmtPct(s.share_last_4w)}</td>
                  <td>{fmtPp(s.share_change_pp)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      </Card>

      {selected && (
        <div className="grid2">
          <Card title={`${selected.skill}: weekly share of vacancies`}>
            <ResponsiveContainer width="100%" height={220}>
              <LineChart data={selected.weekly} margin={{ right: 16 }}>
                <CartesianGrid vertical={false} stroke="var(--grid)" />
                <XAxis dataKey="week" tickFormatter={fmtWeek} tick={AXIS} />
                <YAxis tickFormatter={(v: number) => fmtPct(v)} tick={AXIS} width={44} />
                <Tooltip
                  labelFormatter={(w) => `Week of ${fmtWeek(String(w))}`}
                  formatter={(v, _n, item) => [
                    `${fmtPct(Number(v), 1)} (${item.payload.n} vacancies)`,
                    "Share",
                  ]}
                />
                <Line dataKey="share" stroke="var(--series-1)" strokeWidth={2} dot={{ r: 4 }} />
              </LineChart>
            </ResponsiveContainer>
          </Card>
          <Card
            title={`Asked together with ${selected.skill}`}
            note="Lift > 1: the pair appears together more often than chance. All time."
          >
            {co.isPending && <Loading what="related skills" />}
            {co.data && (
              <table>
                <thead>
                  <tr>
                    <th>Skill</th>
                    <th>Both</th>
                    <th title={`Share of ${selected.skill} vacancies that also ask for it`}>
                      Conf.
                    </th>
                    <th>Lift</th>
                  </tr>
                </thead>
                <tbody>
                  {co.data.partners.map((p) => (
                    <tr key={p.skill_id}>
                      <td>{p.skill}</td>
                      <td>{p.n_both}</td>
                      <td>{fmtPct(p.confidence)}</td>
                      <td>{p.lift.toFixed(2)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            {co.data === null && <p className="muted">No co-occurrence data.</p>}
          </Card>
        </div>
      )}

      <Card
        title="Junior-friendly and AI-skill share by week"
        note={junior.data && `${junior.data.definition} ${ai.data?.definition ?? ""}`}
      >
        {(junior.error || ai.error) && <ErrorBox error={junior.error ?? ai.error} />}
        {shares.length > 0 && (
          <ResponsiveContainer width="100%" height={240}>
            <LineChart data={shares} margin={{ right: 16 }}>
              <CartesianGrid vertical={false} stroke="var(--grid)" />
              <XAxis dataKey="week" tickFormatter={fmtWeek} tick={AXIS} />
              <YAxis tickFormatter={(v: number) => fmtPct(v)} tick={AXIS} width={44} />
              <Tooltip
                labelFormatter={(w, p) =>
                  `Week of ${fmtWeek(String(w))} · ${String(p[0]?.payload?.total ?? "?")} vacancies`
                }
                formatter={(v, name) => [fmtPct(v == null ? null : Number(v), 1), name]}
              />
              <Legend />
              <Line
                name="Junior-friendly"
                dataKey="junior"
                stroke="var(--series-1)"
                strokeWidth={2}
                dot={{ r: 4 }}
                connectNulls
              />
              <Line
                name="Asks for AI skills"
                dataKey="ai"
                stroke="var(--series-2)"
                strokeWidth={2}
                dot={{ r: 4 }}
                connectNulls
              />
            </LineChart>
          </ResponsiveContainer>
        )}
      </Card>
    </>
  );
}
