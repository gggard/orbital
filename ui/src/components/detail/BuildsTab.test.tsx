import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import BuildsTab, {
  deployStage,
  duration,
  otherRepository,
  rollbackBlocked,
  servingBuildId,
  triggerText,
} from "./BuildsTab";
import { makeApp, makeBuild } from "@/test-utils/fixtures";
import type { BuildOut } from "@/lib/types";

let builds: BuildOut[] | undefined;
const useBuildLogs = vi.fn();
const rollbackApp = vi.fn();
const deployApp = vi.fn();
const mutate = vi.fn();
vi.mock("@/lib/api", () => ({
  useBuilds: () => ({ data: builds, mutate }),
  useBuildLogs: (appId: string, buildId: string | null) => useBuildLogs(appId, buildId),
  rollbackApp: (...a: unknown[]) => rollbackApp(...a),
  deployApp: (...a: unknown[]) => deployApp(...a),
}));

const APP = makeApp({ id: "a1", slug: "sales", current_build_id: "b3", deployed_build_id: "b3" });

const FAILED_LOG = [
  "--- fetch ---",
  "[fetch] cloning https://example.com/repo.git (branch main)",
  "[fetch] at commit 9c41e07aaaa",
  "--- detect ---",
  "[detect] using ./requirements.txt",
  "--- buildkit ---",
  "#7 [4/5] RUN uv pip install --system -r /tmp/deps/requirements.txt",
  "#7 0.231   × No solution found when resolving dependencies:",
  "#7 ERROR: process did not complete successfully: exit code: 1",
].join("\n");

const rowOf = (id: string) => document.querySelector<HTMLElement>(`tr[data-build-id="${id}"]`)!;
const dataRows = () => screen.getAllByRole("row").slice(1);

beforeEach(() => {
  builds = undefined;
  rollbackApp.mockReset().mockResolvedValue({});
  deployApp.mockReset().mockResolvedValue({});
  mutate.mockReset();
  useBuildLogs.mockReset().mockImplementation((_a: string, id: string | null) => ({
    data: id === "b2" ? "step 1\nstep 2" : id === "b9" ? FAILED_LOG : undefined,
  }));
});

describe("BuildsTab", () => {
  it("shows a loading state, then an empty state", () => {
    const { rerender } = render(<BuildsTab app={APP} />);
    expect(screen.getByText("loading builds…")).toBeInTheDocument();
    builds = [];
    rerender(<BuildsTab app={APP} />);
    expect(screen.getByText("no builds yet")).toBeInTheDocument();
  });

  it("lists builds newest first: commit, trigger, result, when, duration", () => {
    builds = [
      makeBuild({ id: "b1", finished_at: "2026-11-01T10:00:45Z", commit_message: "Initial forecast", trigger: "create" }),
      makeBuild({ id: "b2", commit_sha: null, trigger: "poll", created_at: "2026-11-02T10:00:00Z", finished_at: "2026-11-02T10:03:30Z" }),
      makeBuild({ id: "b3", phase: "running", trigger: "manual", requested_by: "alice@acme.com", created_at: "2026-11-03T10:00:00Z", finished_at: null }),
    ];
    render(<BuildsTab app={{ ...APP, deployed_build_id: "b1" }} />);
    expect(screen.getAllByRole("columnheader").map((h) => h.textContent)).toEqual([
      "Commit", "Triggered by", "Result", "When", "Duration", "Actions",
    ]);
    const rows = dataRows();
    expect(rows.map((r) => r.getAttribute("data-build-id"))).toEqual(["b3", "b2", "b1"]);
    const cells = (r: HTMLElement) => within(r).getAllByRole("cell").map((c) => c.textContent);
    expect(cells(rows[2]).slice(0, 5)).toEqual(["abcdef1Initial forecast", "created", "Serving", expect.stringMatching(/Nov/), "45s"]);
    expect(cells(rows[1]).slice(0, 5)).toEqual(["b2", "git poll", "succeeded", expect.stringMatching(/Nov/), "3m 30s"]);
    expect(cells(rows[0]).slice(0, 5)).toEqual(["abcdef1building…", "alice@acme.com", "running", expect.stringMatching(/Nov/), "—"]);
    // dates are <Time> elements, machine-readable
    expect(rows[2].querySelector("time")).toHaveAttribute("dateTime", "2026-11-01T10:00:00.000Z");
  });

  it("toggles a build's log with its row or its commit button", async () => {
    builds = [makeBuild({ id: "b1" }), makeBuild({ id: "b2" })];
    render(<BuildsTab app={APP} />);
    expect(useBuildLogs).toHaveBeenLastCalledWith("a1", null); // nothing opens for a succeeded build

    fireEvent.click(rowOf("b2"));
    expect(await screen.findByRole("heading", { name: /Build abcdef1 log/ })).toBeInTheDocument();
    expect(screen.getByTestId("build-log")).toHaveTextContent("step 1 step 2");
    expect(useBuildLogs).toHaveBeenLastCalledWith("a1", "b2");
    expect(rowOf("b2")).toHaveClass("Mui-selected");
    const commit = screen.getByRole("button", { name: "Log of build b2 (commit abcdef1)" });
    expect(commit).toHaveAttribute("aria-expanded", "true");

    fireEvent.click(screen.getByRole("button", { name: "Log of build b1 (commit abcdef1)" }));
    expect(await screen.findByText("Loading log…")).toBeInTheDocument();
    expect(commit).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(rowOf("b1"));
    expect(useBuildLogs).toHaveBeenLastCalledWith("a1", null);
  });

  it("opens a running build only while the app builds, not from a stale list", () => {
    builds = [makeBuild({ id: "b1" }), makeBuild({ id: "b2", phase: "running" })];
    const { rerender } = render(<BuildsTab app={{ ...APP, state: "running" }} />);
    // the cached list is behind the app: wait for it
    expect(useBuildLogs).toHaveBeenLastCalledWith("a1", null);
    builds = [makeBuild({ id: "b1" }), makeBuild({ id: "b2" })];
    rerender(<BuildsTab app={{ ...APP, state: "running" }} />);
    expect(useBuildLogs).toHaveBeenLastCalledWith("a1", null);
    // a later build that does run opens no more: the reader has the list now
    builds = [makeBuild({ id: "b1" }), makeBuild({ id: "b2", phase: "running" })];
    rerender(<BuildsTab app={{ ...APP, state: "building" }} />);
    expect(useBuildLogs).toHaveBeenLastCalledWith("a1", null);
  });

  it("opens the running latest build of a building app", () => {
    builds = [makeBuild({ id: "b1" }), makeBuild({ id: "b2", phase: "running" })];
    render(<BuildsTab app={{ ...APP, state: "building" }} />);
    expect(useBuildLogs).toHaveBeenLastCalledWith("a1", "b2");
  });

  it("opens a failed latest build's log, grouped by stage, with a skipped deploy", () => {
    builds = [
      makeBuild({ id: "b3", commit_message: "Add confidence band toggle" }),
      makeBuild({ id: "b9", phase: "failed", commit_sha: "9c41e07aaaa", commit_message: "Upgrade prophet", trigger: "webhook" }),
    ];
    render(<BuildsTab app={{ ...APP, state: "build_failed", current_build_id: "b9", deployed_build_id: "b3" }} />);
    expect(useBuildLogs).toHaveBeenLastCalledWith("a1", "b9");
    expect(screen.getByRole("heading", { name: /Build 9c41e07 log/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /failed: Build/ })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByTestId("stage-deploy")).toHaveTextContent("skipped · the previous build keeps serving");
    expect(within(rowOf("b9")).getByText("push webhook")).toBeInTheDocument();
    expect(within(rowOf("b3")).getByTestId("serving")).toHaveTextContent("Serving");
  });

  it("retries the latest failed build (a redeploy; a pinned app keeps its commit)", async () => {
    const onRolledBack = vi.fn();
    builds = [
      makeBuild({ id: "b1", phase: "failed" }),
      makeBuild({ id: "b3" }),
      makeBuild({ id: "b9", phase: "failed" }),
    ];
    const app = { ...APP, state: "build_failed" as const, current_build_id: "b9" };
    const { unmount } = render(<BuildsTab app={app} onRolledBack={onRolledBack} />);
    const retry = screen.getAllByRole("button", { name: "Retry" });
    expect(retry).toHaveLength(1); // the older failure has none
    expect(within(rowOf("b9")).getByRole("button", { name: "Retry" })).toBe(retry[0]);
    fireEvent.click(retry[0]);
    expect(useBuildLogs).toHaveBeenLastCalledWith("a1", "b9"); // the row didn't toggle
    await vi.waitFor(() => expect(onRolledBack).toHaveBeenCalledWith("retry scheduled"));
    expect(deployApp).toHaveBeenCalledWith("a1", undefined);
    expect(mutate).toHaveBeenCalled();
    unmount();

    render(<BuildsTab app={{ ...app, pinned_commit: "f".repeat(40) }} onRolledBack={onRolledBack} />);
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await vi.waitFor(() => expect(deployApp).toHaveBeenLastCalledWith("a1", "f".repeat(40)));
  });

  it("reports a refused retry, and offers none while building or to viewers", async () => {
    const onRolledBack = vi.fn();
    deployApp.mockRejectedValue(new Error("the app is being deleted"));
    builds = [makeBuild({ id: "b9", phase: "failed" })];
    const app = { ...APP, state: "build_failed" as const, current_build_id: "b9", deployed_build_id: null };
    const { unmount } = render(<BuildsTab app={app} onRolledBack={onRolledBack} />);
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await vi.waitFor(() => expect(onRolledBack).toHaveBeenCalledWith("the app is being deleted"));
    unmount();

    const r = render(<BuildsTab app={{ ...app, state: "deleting" }} />);
    expect(screen.getByRole("button", { name: "Retry" })).toBeDisabled();
    r.unmount();
    render(<BuildsTab app={app} readOnly />);
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(screen.queryByRole("columnheader", { name: "Actions" })).toBeNull();
  });

  it("offers to roll back to redeployable builds but the serving one, with a confirmation", async () => {
    const onRolledBack = vi.fn();
    builds = [
      makeBuild({ id: "b0", redeployable: false }),
      makeBuild({ id: "b1", redeployable: true, commit_sha: "1234567890abcdef" }),
      makeBuild({ id: "b2", phase: "failed", redeployable: false }),
      makeBuild({ id: "b3", redeployable: true }),
    ];
    render(<BuildsTab app={APP} onRolledBack={onRolledBack} />);
    const buttons = screen.getAllByRole("button", { name: "Roll back to this" });
    expect(buttons).toHaveLength(1);
    expect(within(rowOf("b1")).getByRole("button", { name: "Roll back to this" })).toBe(buttons[0]);

    fireEvent.click(buttons[0]);
    expect(useBuildLogs).not.toHaveBeenLastCalledWith("a1", "b1"); // the row didn't toggle
    const dialog = await screen.findByRole("dialog", { name: "Roll back to 1234567?" });
    expect(dialog).toHaveTextContent("build b1 (commit 1234567890)");
    expect(dialog).toHaveTextContent("pinned to that commit");
    fireEvent.click(within(dialog).getByRole("button", { name: "Roll back" }));
    await vi.waitFor(() => expect(onRolledBack).toHaveBeenCalledWith("rolling back to build b1"));
    expect(rollbackApp).toHaveBeenCalledWith("a1", "b1");
    expect(mutate).toHaveBeenCalled();
  });

  it("reports a refused rollback", async () => {
    const onRolledBack = vi.fn();
    rollbackApp.mockRejectedValue(new Error("a build is in progress"));
    builds = [makeBuild({ id: "b1", redeployable: true, commit_sha: null }), makeBuild({ id: "b3" })];
    render(<BuildsTab app={APP} onRolledBack={onRolledBack} />);
    fireEvent.click(screen.getByRole("button", { name: "Roll back to this" }));
    const dialog = await screen.findByRole("dialog", { name: "Roll back to build b1?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Roll back" }));
    await vi.waitFor(() => expect(onRolledBack).toHaveBeenCalledWith("a build is in progress"));
  });

  it("disables the rollback while building, and hides it from viewers", () => {
    builds = [makeBuild({ id: "b1", redeployable: true }), makeBuild({ id: "b3", phase: "running" })];
    const { unmount } = render(<BuildsTab app={{ ...APP, state: "building", deployed_build_id: "b0" }} />);
    expect(screen.getByRole("button", { name: "Roll back to this" })).toBeDisabled();
    unmount();
    render(<BuildsTab app={{ ...APP, deployed_build_id: "b0" }} readOnly />);
    expect(screen.queryByRole("button", { name: "Roll back to this" })).toBeNull();
  });

  it("keeps long commit messages on one line, in full in a tooltip", () => {
    const long = "A very long commit subject ".repeat(12).trim();
    builds = Array.from({ length: 60 }, (_, i) =>
      makeBuild({ id: `b${i}`, commit_message: i === 59 ? long : `commit ${i}` }),
    );
    render(<BuildsTab app={{ ...APP, deployed_build_id: "b59" }} />);
    expect(dataRows()).toHaveLength(60);
    expect(screen.getByText(long)).toHaveAttribute("title", long);
  });
});

describe("builds of another repository (issue #384)", () => {
  it("are marked, and not offered for rollback", () => {
    builds = [
      makeBuild({ id: "b0", repo_url: "https://example.com/old.git" }),
      makeBuild({ id: "b2", redeployable: true }),
      makeBuild({ id: "b3" }),
    ];
    render(<BuildsTab app={APP} />);
    expect(within(rowOf("b0")).getByText("other repository")).toBeInTheDocument();
    expect(within(rowOf("b2")).queryByText("other repository")).toBeNull();
    expect(otherRepository(APP, makeBuild({ repo_url: null }))).toBe(false);
    expect(otherRepository(APP, makeBuild({ repo_url: "https://example.com/old.git" }))).toBe(true);
  });
});

describe("helpers", () => {
  it("rollbackBlocked says why a rollback can't be asked for now", () => {
    expect(rollbackBlocked(makeApp({ state: "building" }))).toBe("a build is in progress");
    expect(rollbackBlocked(makeApp({ state: "deleting" }))).toBe("the app is being deleted");
    for (const state of ["running", "sleeping", "build_failed", "deploy_failed"] as const) {
      expect(rollbackBlocked(makeApp({ state }))).toBeNull();
    }
  });

  it("triggerText", () => {
    const t = (trigger: BuildOut["trigger"], requested_by: string | null = null) =>
      triggerText(makeBuild({ trigger, requested_by }));
    expect(t("create", "bob@x")).toBe("created");
    expect(t("manual", "alice@acme.com")).toBe("alice@acme.com");
    expect(t("manual")).toBe("manual deploy");
    expect(t("webhook")).toBe("push webhook");
    expect(t("poll")).toBe("git poll");
    expect(t("settings")).toBe("settings change");
    expect(t("repo_change")).toBe("repository change");
    expect(t(null)).toBe("—");
  });

  it("duration", () => {
    expect(duration("2026-11-01T10:00:00Z", null)).toBe("—");
    expect(duration("2026-11-01T10:00:00Z", "2026-11-01T10:00:22Z")).toBe("22s");
    expect(duration("2026-11-01T10:00:00Z", "2026-11-01T10:01:04Z")).toBe("1m 04s");
    expect(duration("2026-11-01T10:00:00Z", "2026-11-01T10:00:00.2Z")).toBe("1s");
    expect(duration("2026-11-01T10:00:10Z", "2026-11-01T10:00:00Z")).toBe("—");
  });

  it("servingBuildId: deployed_build_id, else a running app's succeeded current build", () => {
    const b = [makeBuild({ id: "b1" }), makeBuild({ id: "b2", phase: "failed" })];
    expect(servingBuildId(makeApp({ deployed_build_id: "b1", current_build_id: "b2" }), b)).toBe("b1");
    expect(servingBuildId(makeApp({ current_build_id: "b1" }), b)).toBe("b1");
    expect(servingBuildId(makeApp({ current_build_id: "b1", state: "deploy_failed" }), b)).toBeNull();
    expect(servingBuildId(makeApp({ current_build_id: "b2" }), b)).toBeNull();
  });

  it("deployStage", () => {
    const failed = makeBuild({ id: "b2", phase: "failed" });
    const ok = makeBuild({ id: "b1" });
    const app = makeApp({ current_build_id: "b2", deployed_build_id: "b1", state: "build_failed" });
    expect(deployStage(app, failed, "b1")).toEqual({ status: "skipped", summary: "skipped · the previous build keeps serving" });
    expect(deployStage({ ...app, deployed_build_id: null }, failed, null).summary).toBe("skipped · nothing is deployed");
    expect(deployStage({ ...app, current_build_id: "b3" }, failed, "b1").summary).toBe("skipped");
    expect(deployStage(app, ok, "b1")).toEqual({ status: "done", summary: "serving now" });
    expect(deployStage({ ...app, state: "deploying" }, ok, "b1").status).toBe("running");
    expect(deployStage({ ...app, state: "deploy_failed" }, ok, "b1").status).toBe("failed");
    expect(deployStage({ ...app, current_build_id: "b1", state: "deploy_failed" }, ok, null).status).toBe("failed");
    expect(deployStage(app, ok, "b0").summary).toBe("deployed · no longer serving");
    expect(deployStage(app, makeBuild({ phase: "running" }), "b1").status).toBe("pending");
  });
});
