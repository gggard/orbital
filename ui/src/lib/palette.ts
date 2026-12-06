// What the ⌘K palette lists (issue #402): the console's pages and the apps
// the user can see, ranked by a fuzzy match on the query, with the recent
// picks first while the query is empty.
import { fuzzyMatch, fuzzyScore, type FuzzyField } from "./fuzzy";
import { APP_TYPE_LABELS } from "./pythonApps";
import type { AppOut, AppState, Me } from "./types";

export interface PageItem {
  readonly kind: "page";
  readonly key: string;
  readonly label: string;
  readonly href: string;
  readonly keywords: readonly string[];
}

export interface AppItem {
  readonly kind: "app";
  readonly key: string;
  readonly app: AppOut;
  readonly href: string;
}

export type PaletteItem = PageItem | AppItem;

const PAGES: readonly (Omit<PageItem, "kind" | "key"> & { readonly show: (me: Me) => boolean })[] = [
  { label: "Apps", href: "/", keywords: ["home", "overview"], show: () => true },
  {
    label: "Credentials",
    href: "/credentials",
    keywords: ["git credentials", "private repositories"],
    show: () => true,
  },
  { label: "My tokens", href: "/tokens", keywords: ["api tokens", "personal"], show: () => true },
  {
    label: "Admin",
    href: "/admin",
    keywords: ["reconciler logs", "dashboard", "scans"],
    show: (me) => me.role === "admin",
  },
];

/** The pages `me` may open (Admin for admins only). */
export function pageItems(me: Me): PageItem[] {
  return PAGES.filter((p) => p.show(me)).map((p) => ({
    kind: "page",
    key: `page:${p.href}`,
    label: p.label,
    href: p.href,
    keywords: p.keywords,
  }));
}

export function appItem(app: AppOut): AppItem {
  return { kind: "app", key: `app:${app.id}`, app, href: `/apps/${app.id}` };
}

/** How the palette names an app's state (as the state chips do). */
export const STATE_LABELS: Record<AppState, string> = {
  created: "queued",
  building: "building",
  deploying: "deploying",
  running: "running",
  sleeping: "sleeping",
  build_failed: "build failed",
  deploy_failed: "deploy failed",
  deleting: "deleting",
};

/** Short type names for the result rows ("Streamlit", "Python", "Static"). */
export const TYPE_LABELS: Record<string, string> = {
  streamlit: "Streamlit",
  python: "Python",
  static: "Static",
};

function fields(item: PaletteItem): FuzzyField[] {
  if (item.kind === "page")
    return [
      { text: item.label, weight: 1 },
      ...item.keywords.map((k) => ({ text: k, weight: 0.8, substringOnly: true })),
    ];
  const { app } = item;
  return [
    { text: app.slug, weight: 1 },
    ...app.tags.map((t) => ({ text: t, weight: 0.7, substringOnly: true })),
    ...app.owner_groups.map((g) => ({ text: g, weight: 0.6, substringOnly: true })),
    { text: APP_TYPE_LABELS[app.app_type] ?? app.app_type, weight: 0.4, substringOnly: true },
  ];
}

export function itemLabel(item: PaletteItem): string {
  return item.kind === "page" ? item.label : item.app.slug;
}

/** Indices of the label's characters the query matched, to highlight. */
export function matchedPositions(query: string, item: PaletteItem): Set<number> {
  const label = itemLabel(item);
  const out = new Set<number>();
  for (const word of query.trim().split(/\s+/).filter(Boolean)) {
    for (const i of fuzzyMatch(word, label)?.positions ?? []) out.add(i);
  }
  return out;
}

export interface Ranked {
  /** The items to show, best first, at most `limit`. */
  readonly items: PaletteItem[];
  /** How many items matched in all (may exceed `items.length`). */
  readonly total: number;
  /** How many of `items` lead as recent picks (empty query only). */
  readonly recentCount: number;
}

/** The items matching `query`, best first. With an empty query: the recent
 *  picks (in order), then the pages, then the apps by slug. */
export function rankItems(
  query: string,
  pages: readonly PageItem[],
  apps: readonly AppItem[],
  recent: readonly string[],
  limit = 50,
): Ranked {
  const all: PaletteItem[] = [...pages, ...apps];
  if (query.trim() === "") {
    const byKey = new Map(all.map((i) => [i.key, i]));
    const recentItems = recent.map((k) => byKey.get(k)).filter((i): i is PaletteItem => !!i);
    const seen = new Set(recentItems.map((i) => i.key));
    const sortedApps = [...apps].sort((a, b) => a.app.slug.localeCompare(b.app.slug));
    const rest = [...pages, ...sortedApps].filter((i) => !seen.has(i.key));
    const items = [...recentItems, ...rest];
    return { items: items.slice(0, limit), total: items.length, recentCount: recentItems.length };
  }
  const recentRank = new Map(recent.map((k, i) => [k, i]));
  const scored: { item: PaletteItem; score: number }[] = [];
  for (const item of all) {
    const score = fuzzyScore(query, fields(item));
    if (score === null) continue;
    // a recent pick wins a tie, and a little more
    const r = recentRank.get(item.key);
    scored.push({ item, score: r === undefined ? score : score * 1.05 + (recent.length - r) });
  }
  scored.sort((a, b) => b.score - a.score || itemLabel(a.item).localeCompare(itemLabel(b.item)));
  return {
    items: scored.slice(0, limit).map((s) => s.item),
    total: scored.length,
    recentCount: 0,
  };
}

// -- recent picks ------------------------------------------------------------

export const RECENT_KEY = "orbital.palette.recent";
export const MAX_RECENT = 5;

function storage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null; // storage disabled (privacy settings)
  }
}

/** The recent picks' keys, newest first; [] for missing or bad data. */
export function readRecent(): string[] {
  try {
    const raw = storage()?.getItem(RECENT_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    const keys = parsed.filter(
      (k): k is string => typeof k === "string" && /^(app|page):.+/.test(k) && k.length <= 200,
    );
    return [...new Set(keys)].slice(0, MAX_RECENT);
  } catch {
    return [];
  }
}

/** Put `key` first in the recent picks. */
export function rememberRecent(key: string): void {
  const next = [key, ...readRecent().filter((k) => k !== key)].slice(0, MAX_RECENT);
  try {
    storage()?.setItem(RECENT_KEY, JSON.stringify(next));
  } catch {
    // full or disabled storage: the palette works without recents
  }
}
