import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import RecentDeploys, { rowAction, triggerLabel } from "./RecentDeploys";
import { makeApp, makeBuild } from "@/test-utils/fixtures";
import type { BuildOut } from "@/lib/types";

let builds: BuildOut[] | undefined;
const rollbackApp = vi.fn();
const mutate = vi.fn();
vi.mock("@/lib/api", () => ({
  useBuilds: () => ({ data: builds, mutate }),
  rollbackApp: (...a: unknown[]) => rollbackApp(...a),
}));

const APP = makeApp({ id: "a1", slug: "sales", deployed_build_id: "b4", current_build_id: "b4" });

// oldest first, as the API lists them
const FIVE = [
  makeBuild({ id: "b0", commit_sha: "0".repeat(40), commit_message: "Oldest", redeployable: true }),
  makeBuild({ id: "b1", commit_sha: "1".repeat(40), commit_message: "Initial dashboard\n\nlong body", trigger: "create", redeployable: true }),
  makeBuild({ id: "b2", commit_sha: "2".repeat(40), commit_message: "Pin plotly", trigger: "webhook", phase: "failed" }),
  makeBuild({ id: "b3", commit_sha: "3".repeat(40), commit_message: "Cache queries", trigger: "poll", redeployable: true }),
  makeBuild({ id: "b4", commit_sha: "4".repeat(40), commit_message: "Regional breakdown", trigger: "webhook", redeployable: true }),
];

const rows = () => screen.getAllByTestId("recent-deploy");

beforeEach(() => {
  builds = undefined;
  rollbackApp.mockReset().mockResolvedValue({});
  mutate.mockReset();
});

describe("triggerLabel", () => {
  it("words every trigger, and nothing for older builds", () => {
    expect(triggerLabel("create")).toBe("created");
    expect(triggerLabel("manual")).toBe("manual deploy");
    expect(triggerLabel("webhook")).toBe("webhook");
    expect(triggerLabel("poll")).toBe("git poll");
    expect(triggerLabel("settings")).toBe("settings change");
    expect(triggerLabel("repo_change")).toBe("repository change");
    expect(triggerLabel(null)).toBeNull();
  });
});

describe("rowAction", () => {
  it("says what each build is to the app", () => {
    expect(rowAction(APP, makeBuild({ id: "b4", redeployable: true }), false)).toBe("serving");
    expect(rowAction(APP, makeBuild({ id: "x", phase: "failed" }), false)).toBe("failed");
    expect(rowAction(APP, makeBuild({ id: "x", phase: "running" }), false)).toBe("building");
    expect(rowAction(APP, makeBuild({ id: "x", phase: "pending" }), false)).toBe("building");
    expect(rowAction(APP, makeBuild({ id: "x", redeployable: true }), false)).toBe("rollback");
    expect(rowAction(APP, makeBuild({ id: "x", redeployable: true }), true)).toBeNull();
    expect(rowAction(APP, makeBuild({ id: "x", redeployable: false }), false)).toBeNull();
  });

  it("falls back to the current build when the API doesn't say what's deployed", () => {
    const app = makeApp({ deployed_build_id: null, current_build_id: "b1" });
    expect(rowAction(app, makeBuild({ id: "b1" }), false)).toBe("serving");
  });
});

describe("RecentDeploys", () => {
  it("shows a skeleton while loading and an empty state", () => {
    const { container, rerender } = render(<RecentDeploys app={APP} />);
    expect(container.querySelector(".MuiSkeleton-root")).toBeInTheDocument();
    builds = [];
    rerender(<RecentDeploys app={APP} />);
    expect(screen.getByText(/no builds yet/i)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /all builds/i })).not.toBeInTheDocument();
  });

  it("lists the last four builds, newest first, with sha, message, trigger and action", () => {
    builds = FIVE;
    render(<RecentDeploys app={APP} />);
    expect(rows()).toHaveLength(4);
    const [serving, cache, failed, initial] = rows();
    expect(serving).toHaveTextContent("4444444");
    expect(serving).toHaveTextContent("Regional breakdown · webhook");
    expect(serving).toHaveTextContent("serving");
    expect(within(serving).queryByRole("button")).not.toBeInTheDocument();
    expect(cache).toHaveTextContent("Cache queries · git poll");
    expect(within(cache).getByRole("button", { name: "Roll back to build b3" })).toBeEnabled();
    expect(failed).toHaveTextContent("build failed");
    expect(within(failed).queryByRole("button")).not.toBeInTheDocument();
    // the message's first line only
    expect(initial).toHaveTextContent("Initial dashboard · created");
    expect(initial).not.toHaveTextContent("long body");
    expect(screen.queryByText("Oldest")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "All builds →" })).toHaveAttribute("href", "/apps/a1?tab=builds");
    expect(within(serving).getByRole("time")).toBeInTheDocument();
  });

  it("shows the build id for builds without a commit message, and a running build", () => {
    builds = [makeBuild({ id: "b9", commit_sha: null, phase: "running" })];
    render(<RecentDeploys app={APP} />);
    expect(rows()[0]).toHaveTextContent("—");
    expect(rows()[0]).toHaveTextContent("build b9");
    expect(rows()[0]).toHaveTextContent("building…");
  });

  it("rolls back with the Builds tab's confirmation and call", async () => {
    builds = FIVE;
    const onRolledBack = vi.fn();
    render(<RecentDeploys app={APP} onRolledBack={onRolledBack} />);
    fireEvent.click(screen.getByRole("button", { name: "Roll back to build b3" }));
    const dialog = screen.getByRole("dialog", { name: "Roll back to build b3?" });
    expect(dialog).toHaveTextContent("sales goes back to build b3 (commit 3333333333), without rebuilding");
    expect(dialog).toHaveTextContent("pinned to that commit");
    fireEvent.click(within(dialog).getByRole("button", { name: "Roll back" }));
    await waitFor(() => expect(onRolledBack).toHaveBeenCalledWith("rolling back to build b3"));
    expect(rollbackApp).toHaveBeenCalledWith("a1", "b3");
    expect(mutate).toHaveBeenCalled();
  });

  it("reports a refused rollback, and cancelling calls nothing", async () => {
    builds = FIVE;
    rollbackApp.mockRejectedValue(new Error("image gone"));
    const onRolledBack = vi.fn();
    render(<RecentDeploys app={APP} onRolledBack={onRolledBack} />);
    fireEvent.click(screen.getByRole("button", { name: "Roll back to build b1" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" }));
    expect(rollbackApp).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "Roll back to build b1" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Roll back" }));
    await waitFor(() => expect(onRolledBack).toHaveBeenCalledWith("image gone"));
  });

  it("disables rollback while the app builds", () => {
    builds = FIVE;
    render(<RecentDeploys app={{ ...APP, state: "building" }} />);
    const b = screen.getByRole("button", { name: "Roll back to build b3" });
    expect(b).toBeDisabled();
    // the tooltip describes the wrapper: a disabled button gets no hover events
    expect(b.parentElement).toHaveAccessibleDescription("a build is in progress");
  });

  it("offers viewers no rollback", () => {
    builds = FIVE;
    render(<RecentDeploys app={APP} readOnly />);
    expect(screen.queryByRole("button", { name: /roll back/i })).not.toBeInTheDocument();
    expect(rows()[0]).toHaveTextContent("serving");
  });

  it("keeps very long commit messages on one line, with the whole message in a title", () => {
    const long = "x".repeat(300);
    builds = [makeBuild({ id: "b4", commit_message: long })];
    render(<RecentDeploys app={APP} />);
    expect(screen.getByTitle(long)).toBeInTheDocument();
  });
});
