"use client";

import { useEffect, useRef } from "react";
import useSWR from "swr";
import type { components } from "./api-schema";
import type {
  ActivityEvent,
  AdminOverviewOut,
  AdminScanOut,
  AnalyticsOut,
  AppClone,
  AppCreate,
  AppOut,
  AppUpdate,
  BuildOut,
  GitCredentialCreate,
  GitCredentialOut,
  GroupsOut,
  Me,
  MetricsOut,
  ScanOut,
  TagsOut,
  TokenCreate,
  TokenCreated,
  TokenOut,
  VulnerabilityOut,
  WebhookSecretOut,
} from "./types";

export class ApiError extends Error {
  status: number;
  constructor(status: number, detail: string) {
    super(detail);
    this.status = status;
  }
}

async function raise(res: Response): Promise<never> {
  let detail = res.statusText;
  try {
    const body = await res.json();
    if (typeof body.detail === "string") detail = body.detail;
    else if (body.detail) detail = JSON.stringify(body.detail);
  } catch {
    /* non-JSON error body */
  }
  throw new ApiError(res.status, detail);
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: { "Content-Type": "application/json", ...init?.headers },
  });
  if (!res.ok) await raise(res);
  return res.headers.get("content-type")?.includes("json")
    ? res.json()
    : (res.text() as Promise<T>);
}

const jsonFetcher = (url: string) => api<never>(url);
const textFetcher = async (url: string) => {
  const res = await fetch(url);
  if (!res.ok) await raise(res);
  return res.text();
};

// -- hooks -----------------------------------------------------------------

export const useMe = () =>
  useSWR<Me, ApiError>("/api/v1/me", jsonFetcher, {
    shouldRetryOnError: false,
    revalidateOnFocus: false,
  });

export const loginUrl = (next: string) =>
  `/api/auth/login?next=${encodeURIComponent(next)}`;

// full navigation: the browser must visit the IdP's end-session endpoint so
// the Keycloak SSO cookie is cleared too, not just our session
export const logout = () => window.location.assign("/api/auth/logout");

// known group directory for group pickers (role config + ORBITAL_KNOWN_GROUPS
// + optional live Keycloak lookup); advisory — free text is still allowed.
// q narrows server-side (case-insensitive substring) for large directories.
export const useGroups = (q = "") =>
  useSWR<GroupsOut>(
    `/api/v1/groups${q ? `?q=${encodeURIComponent(q)}` : ""}`,
    jsonFetcher,
    {
      revalidateOnFocus: false,
      dedupingInterval: 60000,
      keepPreviousData: true,
    },
  );

// known tag directory for tag pickers, collected from apps visible to the
// current user (GET /api/v1/tags); advisory — free-typed tags are still
// allowed. q narrows server-side (case-insensitive substring).
export const useTags = (q = "") =>
  useSWR<TagsOut>(
    `/api/v1/tags${q ? `?q=${encodeURIComponent(q)}` : ""}`,
    jsonFetcher,
    {
      revalidateOnFocus: false,
      dedupingInterval: 60000,
      keepPreviousData: true,
    },
  );

export const useApps = () =>
  useSWR<AppOut[]>("/api/v1/apps", jsonFetcher, { refreshInterval: 4000 });

export const useApp = (id: string) =>
  useSWR<AppOut>(`/api/v1/apps/${id}`, jsonFetcher, {
    refreshInterval: 4000,
    shouldRetryOnError: false,
  });

/** The app's builds. Pass the app's state: a change of it (a build ending,
 * a deploy starting) refetches at once, instead of up to 5 s later. */
export function useBuilds(id: string, appState?: string) {
  const swr = useSWR<BuildOut[]>(`/api/v1/apps/${id}/builds`, jsonFetcher, {
    refreshInterval: 5000,
  });
  const { mutate } = swr;
  const seen = useRef(appState);
  useEffect(() => {
    if (appState === seen.current) return;
    seen.current = appState;
    void mutate();
  }, [appState, mutate]);
  return swr;
}

export const useAppLogs = (id: string, follow: boolean, tail = 500) =>
  useSWR<string>(`/api/v1/apps/${id}/logs?tail=${tail}`, textFetcher, {
    refreshInterval: follow ? 3000 : 0,
    keepPreviousData: true,
  });

export const useBuildLogs = (appId: string, buildId: string | null) =>
  useSWR<string>(
    buildId ? `/api/v1/apps/${appId}/builds/${buildId}/logs` : null,
    textFetcher,
    { refreshInterval: 4000, keepPreviousData: true },
  );

export const useAppMetrics = (id: string) =>
  useSWR<MetricsOut>(`/api/v1/apps/${id}/metrics`, jsonFetcher, {
    refreshInterval: 10000,
    keepPreviousData: true,
  });

export const useAppAnalytics = (id: string) =>
  useSWR<AnalyticsOut>(`/api/v1/apps/${id}/analytics`, jsonFetcher, {
    refreshInterval: 30000,
    keepPreviousData: true,
  });

export const useAdminOverview = (enabled = true) =>
  useSWR<AdminOverviewOut>(enabled ? "/api/v1/admin/overview" : null, jsonFetcher, {
    refreshInterval: 5000,
    keepPreviousData: true,
  });

export const useActivity = (enabled = true, limit = 20) =>
  useSWR<ActivityEvent[]>(
    enabled ? `/api/v1/admin/activity?limit=${limit}` : null,
    jsonFetcher,
    { refreshInterval: 10000, keepPreviousData: true },
  );

export const useAppScans = (id: string) =>
  useSWR<ScanOut[]>(`/api/v1/apps/${id}/scans`, jsonFetcher, {
    refreshInterval: 5000,
  });

export const useScanVulnerabilities = (appId: string, scanId: string | null) =>
  useSWR<VulnerabilityOut[]>(
    scanId ? `/api/v1/apps/${appId}/scans/${scanId}/vulnerabilities` : null,
    jsonFetcher,
  );

export const useAdminScans = (enabled = true) =>
  useSWR<AdminScanOut[]>(enabled ? "/api/v1/admin/scans" : null, jsonFetcher, {
    refreshInterval: 5000,
    keepPreviousData: true,
  });

export const useAdminScanVulnerabilities = (scanId: string | null) =>
  useSWR<VulnerabilityOut[]>(
    scanId ? `/api/v1/admin/scans/${scanId}/vulnerabilities` : null,
    jsonFetcher,
  );

export const useAdminLogs = (tail = 500) =>
  useSWR<string>(`/api/v1/admin/logs?tail=${tail}`, textFetcher, {
    refreshInterval: 4000,
    keepPreviousData: true,
  });

export const useSecrets = (id: string) =>
  useSWR<string>(`/api/v1/apps/${id}/secrets`, textFetcher, {
    revalidateOnFocus: false,
  });

// git credentials for private repositories, as listed (never their secret)
export const useGitCredentials = (enabled = true) =>
  useSWR<GitCredentialOut[]>(enabled ? "/api/v1/git-credentials" : null, jsonFetcher, {
    revalidateOnFocus: false,
  });

export const useTokens = () =>
  useSWR<TokenOut[]>("/api/v1/me/tokens", jsonFetcher, { revalidateOnFocus: false });

// -- mutations -------------------------------------------------------------

export const createApp = (body: AppCreate) =>
  api<AppOut>("/api/v1/apps", { method: "POST", body: JSON.stringify(body) });

// a new app from another one's settings (issue #385); a field left out is the source's
export const cloneApp = (id: string, body: AppClone) =>
  api<AppOut>(`/api/v1/apps/${id}/clone`, { method: "POST", body: JSON.stringify(body) });

export const patchApp = (id: string, body: AppUpdate) =>
  api<AppOut>(`/api/v1/apps/${id}`, { method: "PATCH", body: JSON.stringify(body) });

export const deleteApp = (id: string) =>
  api(`/api/v1/apps/${id}`, { method: "DELETE" });

// the branch head (unpins the app), or with `commit`, that commit (pins it)
export const deployApp = (id: string, commit?: string) =>
  api(`/api/v1/apps/${id}/deploy`, {
    method: "POST",
    ...(commit ? { body: JSON.stringify({ commit }) } : {}),
  });

// redeploy an earlier build, without rebuilding; pins the app (issue #355)
export const rollbackApp = (id: string, buildId: string) =>
  api(`/api/v1/apps/${id}/rollback`, {
    method: "POST",
    body: JSON.stringify({ build_id: buildId }),
  });

export const rebootApp = (id: string) =>
  api(`/api/v1/apps/${id}/reboot`, { method: "POST" });

export const wakeApp = (id: string) =>
  api(`/api/v1/apps/${id}/wake`, { method: "POST" });

export const requestScan = (id: string) =>
  api(`/api/v1/apps/${id}/scan`, { method: "POST" });

export const putSecrets = (id: string, secrets_toml: string) =>
  api(`/api/v1/apps/${id}/secrets`, {
    method: "PUT",
    body: JSON.stringify({ secrets_toml }),
  });

// a new secret, replacing any previous one; returned once
export const rotateWebhookSecret = (id: string) =>
  api<WebhookSecretOut>(`/api/v1/apps/${id}/webhook-secret`, { method: "POST" });

export const deleteWebhookSecret = (id: string) =>
  api(`/api/v1/apps/${id}/webhook-secret`, { method: "DELETE" });

export const createToken = (body: TokenCreate) =>
  api<TokenCreated>("/api/v1/me/tokens", { method: "POST", body: JSON.stringify(body) });

export const revokeToken = (id: string) => api(`/api/v1/me/tokens/${id}`, { method: "DELETE" });

export const createGitCredential = (body: GitCredentialCreate) =>
  api<GitCredentialOut>("/api/v1/git-credentials", { method: "POST", body: JSON.stringify(body) });

export const deleteGitCredential = (id: string) =>
  api(`/api/v1/git-credentials/${id}`, { method: "DELETE" });

// -- repository inspection (issue #400) ------------------------------------

export type RepoInspectIn = components["schemas"]["RepoInspectIn"];
export type RepoInspectOut = components["schemas"]["RepoInspectOut"];

// what's in a repository before an app is made from it: reachable, public or
// private, default branch, detected type; a repository git can't read is a
// 200 with `reachable: false` and `error_code`. 429 when rate limited.
export const inspectRepo = (body: RepoInspectIn, signal?: AbortSignal) =>
  api<RepoInspectOut>("/api/v1/repos/inspect", {
    method: "POST",
    body: JSON.stringify(body),
    signal,
  });
