import { useSyncExternalStore } from "react";

export const PAGES = ["trends", "salaries", "search", "ask"] as const;
export type Page = (typeof PAGES)[number];

/** Hash routing (#/search): works on GitHub Pages without a 404 fallback. */
export function pageFromHash(hash: string): Page {
  const name = hash.replace(/^#\/?/, "").split("?")[0] ?? "";
  return (PAGES as readonly string[]).includes(name) ? (name as Page) : "trends";
}

function subscribe(cb: () => void): () => void {
  window.addEventListener("hashchange", cb);
  return () => window.removeEventListener("hashchange", cb);
}

export function usePage(): Page {
  return useSyncExternalStore(subscribe, () => pageFromHash(window.location.hash));
}
