import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import OverviewTab from "./OverviewTab";
import { makeApp, makeBuild, makeMe } from "@/test-utils/fixtures";
import type { AppOut, BuildOut, MetricsOut } from "@/lib/types";

let builds: BuildOut[] | undefined;
let metrics: MetricsOut | undefined;
vi.mock("@/lib/api", () => ({
  useBuilds: () => ({ data: builds, mutate: vi.fn() }),
  useAppMetrics: () => ({ data: metrics }),
  useMe: () => ({ data: makeMe({ hibernation_timeout_seconds: 12 * 3600 }) }),
  rollbackApp: vi.fn(),
}));

const SHA = "f2777fb" + "0".repeat(33);
const ago = (minutes: number) => new Date(Date.now() - minutes * 60_000).toISOString();

function serving(overrides: Partial<AppOut> = {}): AppOut {
  return makeApp({
    id: "ed21d9cba3e1",
    repo_url: "https://github.com/acme/sales-dashboard.git",
    main_file: "dashboard.py",
    tags: ["finance", "weekly"],
    current_build_id: "b2",
    deployed_build_id: "b2",
    current_commit: SHA,
    deployed_at: ago(120),
    last_active_at: ago(4),
    hibernate_enabled: true,
    ...overrides,
  });
}

function usage(overrides: Partial<MetricsOut> = {}): MetricsOut {
  return {
    available: true,
    limits: { cpu: 1, mem: 2 ** 30 },
    current: { t: 3, cpu: 0.134, mem: 191 * 2 ** 20 },
    series: [
      { t: 1, cpu: 0.1, mem: 180 * 2 ** 20 },
      { t: 2, cpu: 0.12, mem: 185 * 2 ** 20 },
      { t: 3, cpu: 0.134, mem: 191 * 2 ** 20 },
    ],
    restarts: { count: 0, last_reason: null, last_at: null },
    storage: null,
    ...overrides,
  };
}

const card = (title: string) =>
  screen.getByRole("heading", { name: title }).closest(".MuiCard-root") as HTMLElement;

beforeEach(() => {
  builds = [
    makeBuild({ id: "b1", commit_sha: "a41c0e2" + "0".repeat(33) }),
    makeBuild({ id: "b2", commit_sha: SHA, commit_message: "Add regional breakdown", trigger: "webhook" }),
  ];
  metrics = usage();
});

describe("OverviewTab: Live", () => {
  it("shows what is deployed, restarts, usage against limits and hibernation", () => {
    render(<OverviewTab app={serving()} />);
    const live = card("Live");
    expect(live).toHaveTextContent("Deployed2 h ago");
    expect(within(live).getByText("f2777fb")).toHaveAttribute("title", SHA);
    expect(live).toHaveTextContent("Restarts0since the last deploy");
    expect(live).toHaveTextContent("CPU · limit 1.00");
    expect(live).toHaveTextContent("134m");
    expect(live).toHaveTextContent("Memory · limit 1.00 GiB");
    expect(live).toHaveTextContent("191 MiB");
    expect(within(live).getByRole("img", { name: /CPU over the last 30 minutes, now 13% of the limit/ })).toBeInTheDocument();
    expect(within(live).getByRole("img", { name: /Memory .* now 19% of the limit/ })).toBeInTheDocument();
    expect(screen.getByTestId("hibernation")).toHaveTextContent(
      "Sleeps after 12 h idle (platform default) · last visit 4 min ago",
    );
    expect(screen.queryByTestId("older-build")).not.toBeInTheDocument();
    expect(screen.queryByTestId("pinned")).not.toBeInTheDocument();
  });

  it("counts restarts, with when and why", () => {
    metrics = usage({ restarts: { count: 3, last_reason: "OOMKilled", last_at: ago(10) } });
    render(<OverviewTab app={serving()} />);
    expect(card("Live")).toHaveTextContent("Restarts3last 10 min ago · OOMKilled");
  });

  it("shows dashes while no usage samples exist", () => {
    metrics = usage({ available: false, current: null, series: [], restarts: null });
    render(<OverviewTab app={serving()} />);
    expect(screen.getByRole("img", { name: "no CPU samples" })).toHaveTextContent("no samples yet");
    expect(card("Live")).toHaveTextContent("Restarts—not reported");
  });

  it("says a never-built app is building, failed, or waits", () => {
    builds = [];
    const never = { current_build_id: null, deployed_build_id: null, current_commit: null, deployed_at: null };
    const { rerender } = render(<OverviewTab app={serving({ ...never, state: "building" })} />);
    expect(screen.getByTestId("never-deployed")).toHaveTextContent("The first build is in progress");
    rerender(<OverviewTab app={serving({ ...never, state: "build_failed" })} />);
    expect(screen.getByTestId("never-deployed")).toHaveTextContent("The first build failed.");
    expect(screen.getByRole("link", { name: "View build log →" })).toHaveAttribute("href", "/apps/ed21d9cba3e1?tab=builds");
    rerender(<OverviewTab app={serving({ ...never, state: "created" })} />);
    expect(screen.getByTestId("never-deployed")).toHaveTextContent("Not deployed yet.");
  });

  it("says a newer build failed while an older one serves", () => {
    builds = [...builds!, makeBuild({ id: "b3", phase: "failed" })];
    render(<OverviewTab app={serving({ state: "build_failed", current_build_id: "b3" })} />);
    const older = screen.getByTestId("older-build");
    expect(older).toHaveTextContent("The latest build (b3) failed; still serving f2777fb.");
    expect(within(older).getByRole("link", { name: "View build log →" })).toHaveAttribute(
      "href",
      "/apps/ed21d9cba3e1?tab=builds",
    );
  });

  it("says a newer build runs while an older one serves", () => {
    builds = [...builds!, makeBuild({ id: "b3", phase: "running", commit_sha: "9".repeat(40) })];
    render(<OverviewTab app={serving({ state: "building", current_build_id: "b3" })} />);
    expect(screen.getByTestId("older-build")).toHaveTextContent("Building 9999999…; still serving f2777fb.");
  });

  it("shows a pinned app's pin, and that pushes won't redeploy it", () => {
    builds = [...builds!, makeBuild({ id: "b3" })];
    render(<OverviewTab app={serving({ pinned_commit: SHA, last_webhook: { at: ago(5), outcome: "pinned", commit: null } })} />);
    expect(screen.getByTestId("older-build")).toHaveTextContent("Serving an older build than the latest (b3).");
    expect(screen.getByTestId("pinned")).toHaveTextContent("Pinned to f2777fb: pushes and the git poll don't redeploy it.");
    expect(card("Source")).toHaveTextContent("last push ignored: the app is pinned");
    expect(card("Source")).toHaveTextContent("paused: the app is pinned");
  });

  it("words a sleeping app, and one that never sleeps", () => {
    const { rerender } = render(<OverviewTab app={serving({ state: "sleeping" })} />);
    expect(screen.getByTestId("hibernation")).toHaveTextContent("Sleeping: the next visit wakes it · last visit");
    // no live usage for a sleeping app
    expect(card("Live")).not.toHaveTextContent("134m");
    rerender(<OverviewTab app={serving({ hibernate_enabled: false, last_active_at: "" })} />);
    expect(screen.getByTestId("hibernation")).toHaveTextContent(/^Never sleeps \(hibernation off\)$/);
  });
});

describe("OverviewTab: Source", () => {
  it("shows the repository, branch, main file, tags, creation and id", () => {
    render(<OverviewTab app={serving()} />);
    const source = card("Source");
    expect(within(source).getByRole("link", { name: "github.com/acme/sales-dashboard" })).toHaveAttribute(
      "href",
      "https://github.com/acme/sales-dashboard.git",
    );
    expect(source).toHaveTextContent("Branchmain");
    expect(source).toHaveTextContent("Main filedashboard.py");
    expect(within(source).getByText("finance")).toBeInTheDocument();
    expect(source).toHaveTextContent("id ed21d9cba3e1");
    // every app has a push webhook URL: no delivery yet, not "manual only"
    expect(source).toHaveTextContent("Deploys onpush webhook · no delivery yet");
    expect(within(source).getByRole("link", { name: "Edit in Settings →" })).toHaveAttribute(
      "href",
      "/apps/ed21d9cba3e1?tab=settings",
    );
  });

  it("shows the start command of a python app and the build of a static site", () => {
    const { rerender } = render(
      <OverviewTab app={serving({ app_type: "python", main_file: null, start_command: "uvicorn main:app", health_path: "/healthz" })} />,
    );
    expect(card("Source")).toHaveTextContent("Start commanduvicorn main:app");
    expect(card("Source")).toHaveTextContent("Health check/healthz");
    rerender(<OverviewTab app={serving({ app_type: "static", main_file: null, build_command: "npm run build", output_dir: "dist" })} />);
    expect(card("Source")).toHaveTextContent("Output directorydist");
    expect(card("Source")).toHaveTextContent("Build commandnpm run build");
    rerender(<OverviewTab app={serving({ app_type: "static", main_file: null, build_command: null })} />);
    expect(card("Source")).toHaveTextContent("Build commandnone");
  });

  it("says how deploys happen: webhook outcome, polling and its errors", () => {
    const { rerender } = render(
      <OverviewTab app={serving({ webhook_secret_set: true, last_webhook: { at: ago(30), outcome: "accepted", commit: SHA } })} />,
    );
    expect(card("Source")).toHaveTextContent("push webhook · last delivery ok 30 min ago");
    rerender(<OverviewTab app={serving({ webhook_secret_set: true })} />);
    expect(card("Source")).toHaveTextContent("push webhook · no delivery yet");
    rerender(
      <OverviewTab app={serving({ poll_enabled: true, poll_interval_seconds: 600, last_polled_at: ago(3) })} />,
    );
    expect(card("Source")).toHaveTextContent("git poll every 10 min · checked 3 min ago");
    rerender(
      <OverviewTab app={serving({ poll_enabled: true, poll_interval_seconds: 600, last_poll_error: "repository not found" })} />,
    );
    expect(card("Source")).toHaveTextContent("last poll failed: repository not found");
  });

  it("names the git credential, and handles ssh repositories", () => {
    render(<OverviewTab app={serving({ repo_url: "git@github.com:acme/x.git", git_credential_name: "deploy-key" })} />);
    expect(card("Source")).toHaveTextContent("github.com/acme/x");
    expect(within(card("Source")).queryByRole("link", { name: "github.com/acme/x" })).not.toBeInTheDocument();
    expect(within(card("Source")).getByRole("link", { name: "deploy-key" })).toHaveAttribute("href", "/credentials");
  });

  it("gives viewers no Edit in Settings or rollback", () => {
    builds = [...builds!.map((b) => ({ ...b, redeployable: true }))];
    render(<OverviewTab app={serving()} readOnly />);
    expect(screen.queryByRole("link", { name: /edit in settings/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /roll back/i })).not.toBeInTheDocument();
  });

  it("lists recent deploys beside the cards", () => {
    builds = [...builds!.map((b) => ({ ...b, redeployable: true }))];
    render(<OverviewTab app={serving()} />);
    expect(screen.getAllByTestId("recent-deploy")).toHaveLength(2);
    expect(screen.getByRole("button", { name: "Roll back to build b1" })).toBeInTheDocument();
  });
});
