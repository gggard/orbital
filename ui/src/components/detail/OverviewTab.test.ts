import { describe, expect, it } from "vitest";
import {
  fmtHours,
  hibernationLabel,
  liveStatus,
  newerBuild,
  shortRepo,
  visibilityLabel,
  webhookOutcome,
} from "./OverviewTab";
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

describe("fmtHours", () => {
  it("is in minutes under an hour, else in hours", () => {
    expect(fmtHours(0.5)).toBe("30 min");
    expect(fmtHours(2)).toBe("2 h");
    expect(fmtHours(1.5)).toBe("1.5 h");
    expect(fmtHours(1.25)).toBe("1.3 h");
  });
});

describe("hibernationLabel", () => {
  it("says the app never sleeps when hibernation is off", () => {
    expect(hibernationLabel(app({ hibernate_enabled: false }), 1)).toBe("Never sleeps (hibernation off)");
  });

  it("uses the app's own timeout when set", () => {
    const a = app({ hibernate_enabled: true, hibernate_after_seconds: 7200 });
    expect(hibernationLabel(a, 12)).toBe("Sleeps after 2 h idle");
  });

  it("labels the platform default when no timeout is set on the app but one is known", () => {
    const a = app({ hibernate_enabled: true, hibernate_after_seconds: null });
    expect(hibernationLabel(a, 0.5)).toBe("Sleeps after 30 min idle (platform default)");
  });

  it("falls back to a generic message when no default is known yet", () => {
    const a = app({ hibernate_enabled: true, hibernate_after_seconds: null });
    expect(hibernationLabel(a, null)).toBe("Sleeps after the platform default idle time");
  });
});

describe("webhookOutcome", () => {
  it("words every outcome, in a colour that says whether it went well", () => {
    expect(webhookOutcome("accepted")).toEqual({ text: "last delivery ok", color: "success.main" });
    expect(webhookOutcome("bad_signature").color).toBe("error.main");
    expect(webhookOutcome("secret_unreadable").color).toBe("error.main");
    expect(webhookOutcome("ignored_branch").text).toBe("last push was to another branch");
    expect(webhookOutcome("pinned").text).toMatch(/pinned/);
    // an outcome a newer control plane adds still reads as something
    expect(webhookOutcome("brand_new" as never)).toEqual({ text: "brand_new", color: "text.secondary" });
  });
});

describe("shortRepo", () => {
  it("drops the scheme, the .git suffix and scp-style colons", () => {
    expect(shortRepo("https://github.com/acme/sales.git")).toBe("github.com/acme/sales");
    expect(shortRepo("ssh://git@host/acme/x")).toBe("git@host/acme/x");
    expect(shortRepo("git@github.com:acme/x.git")).toBe("github.com/acme/x");
  });
});

describe("liveStatus", () => {
  it("is serving once a build was deployed", () => {
    expect(liveStatus(app({ current_commit: "a".repeat(40) }))).toEqual({ kind: "serving" });
    expect(liveStatus(app({ deployed_build_id: "b1" }))).toEqual({ kind: "serving" });
  });

  it("says whether a never-deployed app is building or failed", () => {
    expect(liveStatus(app({ state: "building" }))).toEqual({ kind: "never", building: true, failed: false });
    expect(liveStatus(app({ state: "build_failed" }))).toEqual({ kind: "never", building: false, failed: true });
    expect(liveStatus(app({ state: "running" }))).toEqual({ kind: "never", building: false, failed: false });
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
