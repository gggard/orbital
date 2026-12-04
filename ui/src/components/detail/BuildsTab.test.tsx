import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import BuildsTab, { otherRepository, rollbackBlocked } from "./BuildsTab";
import { makeApp, makeBuild } from "@/test-utils/fixtures";
import type { BuildOut } from "@/lib/types";

let builds: BuildOut[] | undefined;
const useBuildLogs = vi.fn();
const rollbackApp = vi.fn();
const mutate = vi.fn();
vi.mock("@/lib/api", () => ({
  useBuilds: () => ({ data: builds, mutate }),
  useBuildLogs: (appId: string, buildId: string | null) => useBuildLogs(appId, buildId),
  rollbackApp: (...a: unknown[]) => rollbackApp(...a),
}));

const APP = makeApp({ id: "a1", slug: "sales", current_build_id: "b3" });

beforeEach(() => {
  builds = undefined;
  rollbackApp.mockReset().mockResolvedValue({});
  mutate.mockReset();
  useBuildLogs.mockReset().mockImplementation((_a: string, id: string | null) => ({
    data: id === "b2" ? "step 1\nstep 2" : undefined,
  }));
});

describe("BuildsTab", () => {
  it("shows an empty state", () => {
    render(<BuildsTab app={APP} />);
    expect(screen.getByText("no builds yet")).toBeInTheDocument();
  });

  it("lists builds newest first with commit and duration", () => {
    builds = [
      makeBuild({ id: "b1", finished_at: "2026-11-01T10:00:45Z" }),
      makeBuild({ id: "b2", commit_sha: null, created_at: "2026-11-02T10:00:00Z", finished_at: "2026-11-02T10:03:30Z" }),
      makeBuild({ id: "b3", phase: "running", created_at: "2026-11-03T10:00:00Z", finished_at: null }),
    ];
    render(<BuildsTab app={{ ...APP, current_build_id: null }} />);
    const rows = screen.getAllByRole("row").slice(1);
    expect(rows.map((r) => within(r).getAllByRole("cell")[0].textContent)).toEqual(["b3", "b2", "b1"]);
    expect(within(rows[2]).getByText("abcdef1234")).toBeInTheDocument();
    expect(within(rows[2]).getByText("45s")).toBeInTheDocument();
    expect(within(rows[1]).getAllByText("—")).toHaveLength(1);
    expect(within(rows[1]).getByText("4m 30s")).toBeInTheDocument();
    expect(within(rows[0]).getByText("—")).toBeInTheDocument();
  });

  it("toggles a build's logs when its row is clicked", async () => {
    builds = [makeBuild({ id: "b1" }), makeBuild({ id: "b2" })];
    render(<BuildsTab app={APP} />);

    fireEvent.click(screen.getByText("b2"));
    expect(await screen.findByText("build b2")).toBeInTheDocument();
    expect(screen.getByText(/step 1/)).toBeInTheDocument();
    expect(useBuildLogs).toHaveBeenLastCalledWith("a1", "b2");

    fireEvent.click(screen.getByText("b1"));
    expect(await screen.findByText("loading…")).toBeInTheDocument();

    fireEvent.click(screen.getByText("b1"));
    expect(useBuildLogs).toHaveBeenLastCalledWith("a1", null);
  });

  it("marks the current build", () => {
    builds = [makeBuild({ id: "b1" }), makeBuild({ id: "b3" })];
    render(<BuildsTab app={APP} />);
    const rows = screen.getAllByRole("row").slice(1);
    expect(within(rows[0]).getByText("current")).toBeInTheDocument();
    expect(within(rows[1]).queryByText("current")).toBeNull();
  });

  it("offers to redeploy the redeployable builds but the current one, with a confirmation", async () => {
    const onRolledBack = vi.fn();
    builds = [
      makeBuild({ id: "b0", redeployable: false }),
      makeBuild({ id: "b1", redeployable: true, commit_sha: "1234567890abcdef" }),
      makeBuild({ id: "b2", phase: "failed", redeployable: false }),
      makeBuild({ id: "b3", redeployable: true }),
    ];
    render(<BuildsTab app={APP} onRolledBack={onRolledBack} />);
    const buttons = screen.getAllByRole("button", { name: "Redeploy this build" });
    expect(buttons).toHaveLength(1);
    expect(within(screen.getAllByRole("row")[3]).getByRole("button")).toBe(buttons[0]); // b1

    fireEvent.click(buttons[0]);
    expect(useBuildLogs).not.toHaveBeenLastCalledWith("a1", "b1"); // the row didn't toggle
    const dialog = await screen.findByRole("dialog", { name: "Redeploy build b1?" });
    expect(dialog).toHaveTextContent("commit 1234567890");
    expect(dialog).toHaveTextContent("pinned to that commit");
    fireEvent.click(within(dialog).getByRole("button", { name: "Redeploy" }));
    await vi.waitFor(() => expect(onRolledBack).toHaveBeenCalledWith("rolling back to build b1"));
    expect(rollbackApp).toHaveBeenCalledWith("a1", "b1");
    expect(mutate).toHaveBeenCalled();
  });

  it("reports a refused rollback", async () => {
    const onRolledBack = vi.fn();
    rollbackApp.mockRejectedValue(new Error("a build is in progress"));
    builds = [makeBuild({ id: "b1", redeployable: true }), makeBuild({ id: "b3" })];
    render(<BuildsTab app={APP} onRolledBack={onRolledBack} />);
    fireEvent.click(screen.getByRole("button", { name: "Redeploy this build" }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Redeploy" }));
    await vi.waitFor(() => expect(onRolledBack).toHaveBeenCalledWith("a build is in progress"));
  });

  it("disables the redeploy while building, and hides it from viewers", () => {
    builds = [makeBuild({ id: "b1", redeployable: true }), makeBuild({ id: "b3", phase: "running" })];
    const { unmount } = render(<BuildsTab app={{ ...APP, state: "building" }} />);
    expect(screen.getByRole("button", { name: "Redeploy this build" })).toBeDisabled();
    unmount();
    render(<BuildsTab app={APP} readOnly />);
    expect(screen.queryByRole("button", { name: "Redeploy this build" })).toBeNull();
  });
});

describe("builds of another repository (issue #384)", () => {
  it("are marked, and not offered for redeploy", () => {
    builds = [
      makeBuild({ id: "b0", repo_url: "https://example.com/old.git" }),
      makeBuild({ id: "b2", redeployable: true }),
      makeBuild({ id: "b3" }),
    ];
    render(<BuildsTab app={APP} />);
    const rows = screen.getAllByRole("row").slice(1); // newest first
    expect(within(rows[2]).getByText("other repository")).toBeInTheDocument();
    expect(within(rows[1]).queryByText("other repository")).toBeNull();
    expect(otherRepository(APP, makeBuild({ repo_url: null }))).toBe(false);
    expect(otherRepository(APP, makeBuild({ repo_url: "https://example.com/old.git" }))).toBe(true);
  });
});

describe("rollbackBlocked", () => {
  it("says why a rollback can't be asked for now", () => {
    expect(rollbackBlocked(makeApp({ state: "building" }))).toBe("a build is in progress");
    expect(rollbackBlocked(makeApp({ state: "deleting" }))).toBe("the app is being deleted");
    for (const state of ["running", "sleeping", "build_failed", "deploy_failed"] as const) {
      expect(rollbackBlocked(makeApp({ state }))).toBeNull();
    }
  });
});
