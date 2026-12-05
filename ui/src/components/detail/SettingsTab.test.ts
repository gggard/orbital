import { describe, expect, it } from "vitest";
import {
  computeAccessDirty,
  computeDirty,
  computeRebuild,
  computeRepoChanged,
  repoUrlError,
  computeHibernateDirty,
  computePollDirty,
  intervalHelperText,
} from "./SettingsTab";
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

describe("computeDirty", () => {
  const fields = { branch: "main", mainFile: "app.py", python: "3.12", buildCommand: "", outputDir: "dist" };

  it("is false when static fields match the app", () => {
    const a = app({ app_type: "static", branch: "main", build_command: null, output_dir: "dist" });
    expect(computeDirty(a, true, fields)).toBe(false);
  });

  it("is true when the static branch changed", () => {
    const a = app({ app_type: "static", branch: "main", build_command: null, output_dir: "dist" });
    expect(computeDirty(a, true, { ...fields, branch: "dev" })).toBe(true);
  });

  it("is true when the static build command changed", () => {
    const a = app({ app_type: "static", branch: "main", build_command: null, output_dir: "dist" });
    expect(computeDirty(a, true, { ...fields, buildCommand: "npm run build" })).toBe(true);
  });

  it("is true when the static output dir changed", () => {
    const a = app({ app_type: "static", branch: "main", build_command: null, output_dir: "dist" });
    expect(computeDirty(a, true, { ...fields, outputDir: "build" })).toBe(true);
  });

  it("is false when streamlit fields match the app", () => {
    const a = app({ branch: "main", main_file: "app.py", python_version: "3.12" });
    expect(computeDirty(a, false, fields)).toBe(false);
  });

  it("is true when the streamlit main file changed", () => {
    const a = app({ branch: "main", main_file: "app.py", python_version: "3.12" });
    expect(computeDirty(a, false, { ...fields, mainFile: "main.py" })).toBe(true);
  });

  it("is true when the streamlit python version changed", () => {
    const a = app({ branch: "main", main_file: "app.py", python_version: "3.12" });
    expect(computeDirty(a, false, { ...fields, python: "3.13" })).toBe(true);
  });
});

describe("repository changes (issue #384)", () => {
  const fields = { branch: "main", mainFile: "app.py", python: "3.12", buildCommand: "", outputDir: "dist" };

  it("are a rebuild for every app type, and ignore surrounding spaces", () => {
    const moved = { ...fields, repoUrl: "https://example.com/moved.git" };
    for (const t of ["streamlit", "static", "python"] as const) {
      const a = app({ app_type: t });
      expect(computeRepoChanged(a, moved)).toBe(true);
      expect(computeDirty(a, t === "static", moved)).toBe(true);
      expect(computeRebuild(a, moved)).toBe(true);
    }
    expect(computeRepoChanged(app({}), { ...fields, repoUrl: " https://example.com/repo.git " })).toBe(false);
    expect(computeRepoChanged(app({}), fields)).toBe(false);
  });

  it("checks the URL's shape", () => {
    expect(repoUrlError("")).toBe("enter the repository URL");
    expect(repoUrlError("ftp://x/y")).toMatch(/remote git URL/);
    expect(repoUrlError("git@github.com:org/x.git")).toBe("");
    expect(repoUrlError("https://github.com/org/x")).toBe("");
  });
});

describe("computeHibernateDirty", () => {
  it("is false when the toggle and timeout match the app", () => {
    const a = app({ hibernate_enabled: true, hibernate_after_seconds: 3600 });
    expect(computeHibernateDirty(a, true, "1")).toBe(false);
  });

  it("is true when the toggle changed", () => {
    const a = app({ hibernate_enabled: false });
    expect(computeHibernateDirty(a, true, "")).toBe(true);
  });

  it("is true when the timeout changed", () => {
    const a = app({ hibernate_enabled: true, hibernate_after_seconds: 3600 });
    expect(computeHibernateDirty(a, true, "2")).toBe(true);
  });

  it("ignores the timeout field while it's blank", () => {
    const a = app({ hibernate_enabled: true, hibernate_after_seconds: 3600 });
    expect(computeHibernateDirty(a, true, "")).toBe(false);
  });
});

describe("computePollDirty", () => {
  it("is false when the toggle and interval match the app", () => {
    const a = app({ poll_enabled: true, poll_interval_seconds: 120 });
    expect(computePollDirty(a, true, "2")).toBe(false);
  });

  it("is true when the toggle changed", () => {
    const a = app({ poll_enabled: false });
    expect(computePollDirty(a, true, "")).toBe(true);
  });

  it("is true when the interval changed", () => {
    const a = app({ poll_enabled: true, poll_interval_seconds: 120 });
    expect(computePollDirty(a, true, "5")).toBe(true);
  });
});

describe("intervalHelperText", () => {
  it("surfaces the out-of-range message first", () => {
    expect(intervalHelperText("too low", ["platform default: 5 min"])).toBe("too low");
  });

  it("joins the available hints with a middle dot", () => {
    expect(intervalHelperText(false, ["platform default: 5 min", "minimum: 1 min"])).toBe(
      "platform default: 5 min · minimum: 1 min",
    );
  });

  it("drops falsy hints", () => {
    expect(intervalHelperText(false, [false, "minimum: 1 min"])).toBe("minimum: 1 min");
  });

  it("falls back to a generic hint when nothing is known", () => {
    expect(intervalHelperText(false, [false, false])).toBe("leave blank to use the platform default");
  });
});

describe("computeAccessDirty", () => {
  it("is dirty when the choice differs from the app's credential, or is a new one", () => {
    const none = app({ git_credential_id: null });
    const withCred = app({ git_credential_id: "c1" });
    expect(computeAccessDirty(none, { mode: "none" })).toBe(false);
    expect(computeAccessDirty(none, { mode: "existing", id: "c1" })).toBe(true);
    expect(computeAccessDirty(withCred, { mode: "existing", id: "c1" })).toBe(false);
    expect(computeAccessDirty(withCred, { mode: "existing", id: "c2" })).toBe(true);
    expect(computeAccessDirty(withCred, { mode: "none" })).toBe(true);
    const fresh = { name: "n", username: "", token: "", privateKey: "", knownHosts: "", share: false };
    expect(computeAccessDirty(withCred, { mode: "new", credential: fresh })).toBe(true);
  });
});
