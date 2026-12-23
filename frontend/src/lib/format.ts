const usd = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  maximumFractionDigits: 0,
});

export const fmtUsd = (n: number): string => usd.format(n);
export const fmtPct = (share: number | null | undefined, digits = 0): string =>
  share == null ? "–" : `${(share * 100).toFixed(digits)}%`;
export function fmtPp(pp: number | null | undefined): string {
  if (pp == null) return "–";
  const v = Math.round(pp * 10) / 10;
  return `${v > 0 ? "+" : v < 0 ? "−" : "±"}${Math.abs(v).toFixed(1)} pp`;
}
export const fmtWeek = (iso: string): string =>
  new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    timeZone: "UTC",
  });

export const SOURCE_NAMES: Record<string, string> = {
  dou: "DOU",
  djinni: "Djinni",
  himalayas: "Himalayas",
  arbeitnow: "Arbeitnow",
  remoteok: "Remote OK",
};

export const REGION_NAMES: Record<string, string> = {
  ALL: "All regions",
  UA: "Ukraine",
  EU_REMOTE: "EU / remote",
  OTHER: "Other",
};

/** Split an answer into text and citation markers: "[3]" → vacancy 3, "[S1]" → statistics. */
export type AnswerPart =
  { kind: "text"; text: string } | { kind: "cite"; n: number } | { kind: "stat"; label: string };

export function splitCitations(answer: string): AnswerPart[] {
  const parts: AnswerPart[] = [];
  const re = /\[(S\d+|\d+)\]/g;
  let last = 0;
  for (const m of answer.matchAll(re)) {
    const idx = m.index;
    if (idx > last) parts.push({ kind: "text", text: answer.slice(last, idx) });
    const tag = m[1] ?? "";
    parts.push(
      tag.startsWith("S") ? { kind: "stat", label: tag } : { kind: "cite", n: Number(tag) },
    );
    last = idx + m[0].length;
  }
  if (last < answer.length) parts.push({ kind: "text", text: answer.slice(last) });
  return parts;
}

/** What the backend's citation post-check found, in words a reader can verify in the answer. */
export function citationLabel(check: Record<string, unknown>): string {
  if (check.grounded !== true) return "Citations incomplete or invalid";
  const uncited = Number(check.uncited_sentences ?? 0);
  if (uncited === 0) return "Every sentence cited";
  return `${uncited} ${uncited === 1 ? "sentence" : "sentences"} without a citation`;
}
