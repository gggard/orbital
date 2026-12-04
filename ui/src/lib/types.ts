// API types, derived from the control plane's OpenAPI schema.
//
// api-schema.ts is GENERATED (`make api-types` from the repo root): never edit
// it by hand. When the API changes, regenerate it and let `tsc` point at the
// console code that needs updating. CI fails if ui/openapi.json or
// api-schema.ts is stale (tests/test_openapi_snapshot.py,
// `npm run api-types:check`).
import type { components } from "./api-schema";

type Schemas = components["schemas"];

export type AppState = Schemas["AppState"];
export type BuildPhase = Schemas["BuildPhase"];
export type AppType = Schemas["AppType"];
export type ScanStatus = Schemas["ScanStatus"];
export type Severity = Schemas["Severity"];
export type PendingAction = Schemas["PendingAction"];

export type ScanOut = Schemas["ScanOut"];
export type AdminScanOut = Schemas["AdminScanOut"];
export type VulnerabilityOut = Schemas["VulnerabilityOut"];
export type AppOut = Schemas["AppOut"];
export type BuildOut = Schemas["BuildOut"];
export type AppCreate = Schemas["AppCreate"];
export type AppUpdate = Schemas["AppUpdate"];
export type AppClone = Schemas["AppClone"];
export type Me = Schemas["MeOut"];
export type GroupsOut = Schemas["GroupsOut"];
export type TagsOut = Schemas["TagsOut"];

export type MetricsPoint = Schemas["MetricsPoint"];
export type RestartInfo = Schemas["RestartInfo"];
export type StorageUsage = Schemas["StorageUsage"];
export type MetricsOut = Schemas["MetricsOut"];

export type AnalyticsDailyPoint = Schemas["AnalyticsDailyPoint"];
export type AnalyticsViewer = Schemas["AnalyticsViewer"];
export type AnalyticsOut = Schemas["AnalyticsOut"];

export type AdminAppOut = Schemas["AdminAppOut"];
export type AdminTotals = Schemas["AdminTotals"];
export type AdminOverviewOut = Schemas["AdminOverviewOut"];
export type NetworkPolicyCheckOut = Schemas["NetworkPolicyCheckOut"];

export type GitCredentialKind = Schemas["GitCredentialKind"];
export type GitCredentialScope = Schemas["GitCredentialScope"];
export type GitCredentialCreate = Schemas["GitCredentialCreate"];
export type GitCredentialOut = Schemas["GitCredentialOut"];

export type TokenCreate = Schemas["TokenCreate"];
export type TokenCreated = Schemas["TokenCreated"];
export type TokenOut = Schemas["TokenOut"];
export type WebhookSecretOut = Schemas["WebhookSecretOut"];

// UI-side refinement: the API types `level` as a free string (it's a plain DB
// column); the activity rail styles these known values and falls back to
// "default" for anything else.
export type ActivityLevel = "success" | "warning" | "error" | "info" | "default";
export type ActivityEvent = Omit<Schemas["EventOut"], "level"> & {
  level: ActivityLevel;
};
