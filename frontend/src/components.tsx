import type { ReactNode } from "react";
import { REGION_NAMES } from "./lib/format";
import type { Region, Seniority } from "./api/client";

export function Card({
  title,
  note,
  children,
}: {
  title: string;
  note?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="card">
      <h2>{title}</h2>
      {note && <p className="note">{note}</p>}
      {children}
    </section>
  );
}

export function Loading({ what }: { what: string }) {
  return (
    <p className="muted" role="status">
      Loading {what}…
    </p>
  );
}

export function ErrorBox({ error }: { error: unknown }) {
  const msg = error instanceof Error ? error.message : String(error);
  return (
    <p className="error" role="alert">
      {msg}
    </p>
  );
}

export function RegionSelect({
  value,
  onChange,
}: {
  value: Region;
  onChange: (r: Region) => void;
}) {
  return (
    <label className="field">
      Region
      <select value={value} onChange={(e) => onChange(e.target.value as Region)}>
        {(["ALL", "UA", "EU_REMOTE"] as const).map((r) => (
          <option key={r} value={r}>
            {REGION_NAMES[r]}
          </option>
        ))}
      </select>
    </label>
  );
}

const SENIORITIES: Seniority[] = ["intern", "junior", "middle", "senior", "lead"];

export function SenioritySelect({
  value,
  onChange,
}: {
  value: Seniority | "";
  onChange: (s: Seniority | "") => void;
}) {
  return (
    <label className="field">
      Seniority
      <select value={value} onChange={(e) => onChange(e.target.value as Seniority | "")}>
        <option value="">Any</option>
        {SENIORITIES.map((s) => (
          <option key={s} value={s}>
            {s}
          </option>
        ))}
      </select>
    </label>
  );
}
