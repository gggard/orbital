"use client";

import { useCallback, useMemo, useSyncExternalStore } from "react";
import type { AdminAppOut, AppState } from "@/lib/types";

/**
 * The apps overview's model (UI-SPEC §3.1): which state category an app is
 * in, what the overview sorts by, and the filters, sort and view it keeps in
 * the URL's query string.
 */

/** The segmented state filter's categories, in its order (All comes first). */
export type Category = "failed" | "in_progress" | "running" | "sleeping";
export const CATEGORIES: readonly Category[] = ["failed", "in_progress", "running", "sleeping"];

// Every AppState, in one table: a new state in the API's enum fails `tsc`
// here until it is given a category and a label.
export const CATEGORY_OF: Record<AppState, Category> = {
  created: "in_progress",
  building: "in_progress",
  deploying: "in_progress",
  deleting: "in_progress",
  running: "running",
  sleeping: "sleeping",
  build_failed: "failed",
  deploy_failed: "failed",
};

/** How a state reads in text (a state dot's label, a status line). */
export const STATE_LABEL: Record<AppState, string> = {
  created: "queued",
  building: "building",
  deploying: "deploying",
  deleting: "deleting",
  running: "running",
  sleeping: "sleeping",
  build_failed: "build failed",
  deploy_failed: "deploy failed",
};

export const CATEGORY_LABEL: Record<Category, string> = {
  failed: "Failed",
  in_progress: "In progress",
  running: "Running",
  sleeping: "Sleeping",
};

const ALL_STATES = Object.keys(CATEGORY_OF) as AppState[];

/** The states in `category`, derived from CATEGORY_OF. */
export function statesOf(category: Category): AppState[] {
  return ALL_STATES.filter((s) => CATEGORY_OF[s] === category);
}

/** Failed or in progress: the "Needs attention" section. */
export function needsAttention(state: AppState): boolean {
  const c = CATEGORY_OF[state];
  return c === "failed" || c === "in_progress";
}

/** Apps per category, plus `all`. */
export function countByCategory(apps: AdminAppOut[]): Record<Category | "all", number> {
  const counts = { all: apps.length, failed: 0, in_progress: 0, running: 0, sleeping: 0 };
  for (const app of apps) counts[CATEGORY_OF[app.state]] += 1;
  return counts;
}

// -- sorting -------------------------------------------------------------------------

export type SortKey = "attention" | "name" | "deployed" | "cpu" | "memory";

export const SORT_LABEL: Record<SortKey, string> = {
  attention: "Needs attention first",
  name: "Name",
  deployed: "Recently deployed",
  cpu: "CPU usage",
  memory: "Memory usage",
};

/** The sorts that need metrics (admins only). */
export const METRIC_SORTS: readonly SortKey[] = ["cpu", "memory"];

const RANK: Record<Category, number> = { failed: 0, in_progress: 1, running: 2, sleeping: 3 };

const bySlug = (a: AdminAppOut, b: AdminAppOut) => a.slug.localeCompare(b.slug);

/** Descending by `value`, missing values last, then by slug. */
function descending(value: (app: AdminAppOut) => number | null) {
  return (a: AdminAppOut, b: AdminAppOut) => {
    const va = value(a);
    const vb = value(b);
    if (va === vb) return bySlug(a, b);
    if (va === null) return 1;
    if (vb === null) return -1;
    return vb - va || bySlug(a, b);
  };
}

const deployedTime = (app: AdminAppOut) => {
  const t = app.deployed_at ? Date.parse(app.deployed_at) : Number.NaN;
  return Number.isNaN(t) ? null : t;
};

const COMPARATORS: Record<SortKey, (a: AdminAppOut, b: AdminAppOut) => number> = {
  attention: (a, b) => RANK[CATEGORY_OF[a.state]] - RANK[CATEGORY_OF[b.state]] || bySlug(a, b),
  name: bySlug,
  deployed: descending(deployedTime),
  cpu: descending((app) => app.cpu),
  memory: descending((app) => app.mem),
};

export function sortApps(apps: AdminAppOut[], sort: SortKey): AdminAppOut[] {
  return [...apps].sort(COMPARATORS[sort]);
}

/** The short form of a commit id, as git shows it. */
export const shortSha = (sha: string) => sha.slice(0, 7);

// -- the URL query ---------------------------------------------------------------------

export type View = "cards" | "table";

export interface OverviewQuery {
  search: string;
  category: Category | null;
  owners: string[];
  tags: string[];
  sort: SortKey;
  view: View;
}

export const DEFAULT_QUERY: OverviewQuery = {
  search: "",
  category: null,
  owners: [],
  tags: [],
  sort: "attention",
  view: "cards",
};

const isCategory = (v: string | null): v is Category => CATEGORIES.includes(v as Category);
const isSort = (v: string | null): v is SortKey => !!v && v in SORT_LABEL;

/** The overview's state from a query string; unknown values are ignored. */
export function parseQuery(search: string): OverviewQuery {
  const params = new URLSearchParams(search);
  const state = params.get("state");
  const sort = params.get("sort");
  const unique = (values: string[]) => [...new Set(values.filter(Boolean))];
  return {
    search: params.get("q") ?? "",
    category: isCategory(state) ? state : null,
    owners: unique(params.getAll("owner")),
    tags: unique(params.getAll("tag")),
    sort: isSort(sort) ? sort : "attention",
    view: params.get("view") === "table" ? "table" : "cards",
  };
}

/** The query string for `query` ("" for the defaults), defaults left out. */
export function serializeQuery(query: OverviewQuery): string {
  const params = new URLSearchParams();
  if (query.search) params.set("q", query.search);
  if (query.category) params.set("state", query.category);
  for (const o of query.owners) params.append("owner", o);
  for (const t of query.tags) params.append("tag", t);
  if (query.sort !== "attention") params.set("sort", query.sort);
  if (query.view !== "cards") params.set("view", query.view);
  const text = params.toString();
  return text ? `?${text}` : "";
}

// Our own history entries announce themselves with this event; the browser's
// back and forward buttons with `popstate`.
const QUERY_EVENT = "orbital:query";

function subscribe(onChange: () => void): () => void {
  window.addEventListener("popstate", onChange);
  window.addEventListener(QUERY_EVENT, onChange);
  return () => {
    window.removeEventListener("popstate", onChange);
    window.removeEventListener(QUERY_EVENT, onChange);
  };
}

const clientSnapshot = () => window.location.search;
const serverSnapshot = () => "";

/**
 * The overview's filters, sort and view, kept in the URL so that a reload,
 * a shared link and back/forward restore them. `update` pushes a history
 * entry, or with `replace` (typing in the search field) replaces the
 * current one. Next.js integrates `history.pushState` with its router
 * (docs: "Linking and Navigating"), so this needs no Suspense boundary the
 * way `useSearchParams` would on a prerendered page.
 */
export function useOverviewQuery(): [
  OverviewQuery,
  (patch: Partial<OverviewQuery>, options?: { replace?: boolean }) => void,
] {
  const search = useSyncExternalStore(subscribe, clientSnapshot, serverSnapshot);
  const query = useMemo(() => parseQuery(search), [search]);
  const update = useCallback(
    (patch: Partial<OverviewQuery>, options: { replace?: boolean } = {}) => {
      const next = serializeQuery({ ...parseQuery(window.location.search), ...patch });
      if (next === window.location.search) return;
      const url = `${window.location.pathname}${next}${window.location.hash}`;
      if (options.replace) window.history.replaceState(null, "", url);
      else window.history.pushState(null, "", url);
      window.dispatchEvent(new Event(QUERY_EVENT));
    },
    [],
  );
  return [query, update];
}

// -- build stages --------------------------------------------------------------------

export type Stage = "fetch" | "detect" | "build" | "deploy";
export const STAGES: readonly Stage[] = ["fetch", "detect", "build", "deploy"];
export type StageStatus = "done" | "active" | "pending" | "unknown";

// the build pod's containers, as the build log's markers name them
// (k8s/inspect.py: "--- fetch ---", "--- detect ---", "--- buildkit ---")
const LOG_MARKERS: Record<string, Stage> = { fetch: "fetch", detect: "detect", buildkit: "build" };

/**
 * The stage a running build has reached, from its log's container markers:
 * the last container whose log could be read. A container that hasn't
 * started yet reads `--- detect --- [unavailable: …]`. null when the log
 * says nothing (no build pod yet, or no log).
 */
export function stageFromLog(log: string | undefined): Stage | null {
  if (!log) return null;
  let reached: Stage | null = null;
  for (const line of log.split("\n")) {
    const m = /^--- (\w+) ---(.*)$/.exec(line);
    if (!m || !(m[1] in LOG_MARKERS)) continue;
    if (m[2].includes("[unavailable")) continue;
    reached = LOG_MARKERS[m[1]];
  }
  return reached;
}

/**
 * Each stage's status for an app in progress. Only what is known: a queued
 * app has started nothing; a building app's build stages are `unknown` until
 * its log says which one runs; a deploying app's image is built.
 */
export function stageStatuses(state: AppState, logStage: Stage | null): Record<Stage, StageStatus> {
  const all = (status: StageStatus) =>
    ({ fetch: status, detect: status, build: status, deploy: status }) as Record<Stage, StageStatus>;
  if (state === "created") return all("pending");
  if (state === "deploying") return { ...all("done"), deploy: "active" };
  if (state !== "building") return all("unknown");
  if (logStage === null || logStage === "deploy")
    return { fetch: "unknown", detect: "unknown", build: "unknown", deploy: "pending" };
  const at = STAGES.indexOf(logStage);
  const out = all("pending");
  STAGES.forEach((stage, i) => {
    if (i < at) out[stage] = "done";
    else if (i === at) out[stage] = "active";
  });
  return out;
}
