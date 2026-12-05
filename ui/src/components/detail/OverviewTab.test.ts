import { describe, expect, it } from "vitest";
import { hibernationLabel, newerBuild, visibilityLabel } from "./OverviewTab";
import { makeBuild } from "@/test-utils/fixtures";
import type { AppOut } from "@/lib/types";

function app(overrides: Partial<AppOut>): AppOut {
  return {
    id: "1",
    slug: "my-app",
    repo_url: "https://example.com/repo.git",
    branch: "main",
    app_type: "streamlit",
    main_file: "app.py",
    python_version: "3.12",
    build_command: null,
    output_dir: "dist",
    start_command: null,
    health_path: null,
    public: false,
    allowed_groups: [],
    owner_groups: [],
    tags: [],
    state: "running",
    pending_action: "none",
    restart_pending: false,
    error: null,
    current_build_id: null,
    pinned_commit: null,
    deployed_build_id: null,
    current_commit: null,
    deployed_at: null,
    last_webhook: null,
    latest_scan: null,
    url: "https://my-app.example.com",
    webhook_path: "/webhooks/1",
    webhook_secret_set: false,
    hibernate_enabled: false,
    hibernate_after_seconds: null,
    poll_enabled: false,
    poll_interval_seconds: null,
    last_polled_at: null,
    last_poll_error: null,
    git_credential_id: null,
    git_credential_name: null,
    storage_size: null,
    last_active_at: "",
    created_at: "",
    updated_at: "",
    ...overrides,
  };
}

describe("visibilityLabel", () => {
  it("is 'public' for public apps", () => {
    expect(visibilityLabel(app({ public: true }))).toBe("public");
  });

  it("lists the allowed groups for private apps", () => {
    expect(visibilityLabel(app({ public: false, allowed_groups: ["team-a", "team-b"] }))).toBe(
      "private — team-a, team-b",
    );
  });

  it("falls back to 'any signed-in user' when no groups are set", () => {
    expect(visibilityLabel(app({ public: false, allowed_groups: [] }))).toBe(
      "private — any signed-in user",
    );
  });
});

describe("hibernationLabel", () => {
  it("is 'disabled' when hibernation is off", () => {
    expect(hibernationLabel(app({ hibernate_enabled: false }), 1)).toBe("disabled");
  });

  it("uses the app's own timeout when set", () => {
    const a = app({ hibernate_enabled: true, hibernate_after_seconds: 7200 });
    expect(hibernationLabel(a, 2)).toBe("sleeps after 2.0h idle");
  });

  it("labels the platform default when no timeout is set on the app but one is known", () => {
    const a = app({ hibernate_enabled: true, hibernate_after_seconds: null });
    expect(hibernationLabel(a, 0.5)).toBe("sleeps after 0.5h (platform default) idle");
  });

  it("falls back to a generic message when no default is known yet", () => {
    const a = app({ hibernate_enabled: true, hibernate_after_seconds: null });
    expect(hibernationLabel(a, null)).toBe("sleeps after the platform default idle");
  });
});

describe("newerBuild", () => {
  const builds = [makeBuild({ id: "b1" }), makeBuild({ id: "b2" }), makeBuild({ id: "b3", phase: "failed" })];

  it("is the latest build when the app runs an older one", () => {
    expect(newerBuild(builds, "b1")?.id).toBe("b3");
    expect(newerBuild(builds, "b2")?.id).toBe("b3");
  });

  it("is null when the app runs the latest build, or nothing known", () => {
    expect(newerBuild(builds, "b3")).toBeNull();
    expect(newerBuild(builds, null)).toBeNull();
    expect(newerBuild(undefined, "b1")).toBeNull();
    expect(newerBuild([], "b1")).toBeNull();
    expect(newerBuild(builds, "gone")).toBeNull();
  });
});
