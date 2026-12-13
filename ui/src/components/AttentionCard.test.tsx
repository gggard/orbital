import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { makeAdminApp } from "@/test-utils/fixtures";
import AttentionCard from "./AttentionCard";

const deployApp = vi.fn();
const useBuildLogs = vi.fn();
vi.mock("@/lib/api", () => ({
  deployApp: (...args: unknown[]) => deployApp(...args),
  useBuildLogs: (...args: unknown[]) => useBuildLogs(...args),
}));

const SERVING = "3b7aa12f00ddc0ffee00000000000000000000aa";
const PINNED = "9c41e07000000000000000000000000000000000";

beforeEach(() => {
  deployApp.mockReset();
  useBuildLogs.mockReset();
  useBuildLogs.mockReturnValue({ data: undefined });
});

const failed = makeAdminApp({
  id: "f1",
  slug: "forecast",
  repo_url: "https://github.com/acme/forecast",
  state: "build_failed",
  error: "detect › pip: No matching distribution found for prophet==2.0",
  current_commit: SERVING,
});

describe("AttentionCard, failed", () => {
  it("shows the error in a code box, the repository and what still serves", () => {
    render(<AttentionCard app={failed} readOnly={false} followLog onAction={vi.fn()} />);
    expect(screen.getByRole("heading", { name: "forecast" })).toBeInTheDocument();
    expect(screen.getByText("github.com/acme/forecast @ main")).toBeInTheDocument();
    const error = screen.getByTestId("app-error");
    expect(error.tagName).toBe("PRE");
    expect(error).toHaveTextContent("No matching distribution found for prophet==2.0");
    expect(screen.getByText(/still serving/)).toHaveTextContent("still serving 3b7aa12");
    // it still serves: it can be opened
    expect(screen.getByRole("link", { name: "Open forecast (new tab)" })).toBeInTheDocument();
  });

  it("links View build log to the app's Builds tab", () => {
    render(<AttentionCard app={failed} readOnly={false} followLog onAction={vi.fn()} />);
    expect(screen.getByRole("link", { name: "View build log" })).toHaveAttribute(
      "href",
      "/apps/f1?tab=builds",
    );
  });

  it("redeploys the branch head and reports it", async () => {
    deployApp.mockResolvedValue(undefined);
    const onAction = vi.fn();
    render(<AttentionCard app={failed} readOnly={false} followLog onAction={onAction} />);
    fireEvent.click(screen.getByRole("button", { name: "Redeploy" }));
    await waitFor(() => expect(onAction).toHaveBeenCalledWith("redeploying forecast"));
    expect(deployApp).toHaveBeenCalledWith("f1", undefined);
  });

  it("rebuilds a pinned app's pinned commit, so a retry doesn't unpin it", async () => {
    deployApp.mockResolvedValue(undefined);
    render(
      <AttentionCard
        app={{ ...failed, pinned_commit: PINNED }}
        readOnly={false}
        followLog
        onAction={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Redeploy" }));
    await waitFor(() => expect(deployApp).toHaveBeenCalledWith("f1", PINNED));
  });

  it("reports a failed redeploy", async () => {
    deployApp.mockRejectedValue(new Error("network down"));
    const onAction = vi.fn();
    render(<AttentionCard app={failed} readOnly={false} followLog onAction={onAction} />);
    fireEvent.click(screen.getByRole("button", { name: "Redeploy" }));
    await waitFor(() => expect(onAction).toHaveBeenCalledWith("network down"));
  });

  it("hides Redeploy from viewers, keeping the build log", () => {
    render(<AttentionCard app={failed} readOnly followLog onAction={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "Redeploy" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View build log" })).toBeInTheDocument();
  });

  it("says nothing serves when no build ever deployed", () => {
    render(
      <AttentionCard app={{ ...failed, current_commit: null }} readOnly={false} followLog onAction={vi.fn()} />,
    );
    expect(screen.queryByText(/still serving/)).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Open forecast/ })).not.toBeInTheDocument();
  });

  it("doesn't claim the failed rollout's commit still serves, and links the logs", () => {
    render(
      <AttentionCard
        app={{ ...failed, state: "deploy_failed", error: "CrashLoopBackOff: back-off" }}
        readOnly={false}
        followLog
        onAction={vi.fn()}
      />,
    );
    expect(screen.queryByText(/still serving/)).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View logs" })).toHaveAttribute("href", "/apps/f1?tab=logs");
    expect(screen.getByText("deploy failed")).toBeInTheDocument();
  });

  it("shows a placeholder for a failure with no message, and a long one whole in the box", () => {
    const { rerender } = render(
      <AttentionCard app={{ ...failed, error: null }} readOnly={false} followLog onAction={vi.fn()} />,
    );
    expect(screen.getByTestId("app-error")).toHaveTextContent("build failed, no message");
    const long = "x".repeat(2000);
    rerender(<AttentionCard app={{ ...failed, error: long }} readOnly={false} followLog onAction={vi.fn()} />);
    expect(screen.getByTestId("app-error")).toHaveTextContent(long);
    expect(useBuildLogs).toHaveBeenCalledWith("f1", null); // a failed app's log isn't read
  });
});

describe("AttentionCard, in progress", () => {
  const building = makeAdminApp({ id: "b1", slug: "inventory-api", state: "building", current_build_id: "build9" });

  it("reads a building app's log for its stage and links the log", () => {
    useBuildLogs.mockReturnValue({ data: "--- fetch ---\nok\n--- detect ---\nok\n--- buildkit ---\n#1" });
    render(<AttentionCard app={building} readOnly followLog onAction={vi.fn()} />);
    expect(useBuildLogs).toHaveBeenCalledWith("b1", "build9");
    expect(screen.getByRole("listitem", { name: "Build: running" })).toBeInTheDocument();
    expect(screen.getByRole("listitem", { name: "Detect: done" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Follow build log" })).toHaveAttribute(
      "href",
      "/apps/b1?tab=builds",
    );
    expect(screen.queryByRole("button", { name: "Redeploy" })).not.toBeInTheDocument();
  });

  it("doesn't read the log when told not to, and says the stage is unknown", () => {
    render(<AttentionCard app={building} readOnly={false} followLog={false} onAction={vi.fn()} />);
    expect(useBuildLogs).toHaveBeenCalledWith("b1", null);
    expect(screen.getByRole("listitem", { name: "Fetch: status unknown" })).toBeInTheDocument();
    expect(screen.getByRole("listitem", { name: "Deploy: not started" })).toBeInTheDocument();
  });

  it("shows a queued app with nothing started, and a deploying one with its image built", () => {
    const { rerender } = render(
      <AttentionCard app={{ ...building, state: "created" }} readOnly={false} followLog onAction={vi.fn()} />,
    );
    expect(screen.getByText("queued")).toBeInTheDocument();
    expect(screen.getByRole("listitem", { name: "Fetch: not started" })).toBeInTheDocument();
    rerender(
      <AttentionCard app={{ ...building, state: "deploying" }} readOnly={false} followLog onAction={vi.fn()} />,
    );
    expect(screen.getByRole("listitem", { name: "Build: done" })).toBeInTheDocument();
    expect(screen.getByRole("listitem", { name: "Deploy: running" })).toBeInTheDocument();
  });

  it("says what still serves during a rebuild", () => {
    render(
      <AttentionCard app={{ ...building, current_commit: SERVING }} readOnly={false} followLog onAction={vi.fn()} />,
    );
    expect(screen.getByText(/still serving/)).toHaveTextContent("still serving 3b7aa12");
  });

  it("shows a deleting app without stages or links", () => {
    render(
      <AttentionCard app={{ ...building, state: "deleting" }} readOnly={false} followLog onAction={vi.fn()} />,
    );
    expect(screen.queryByRole("list", { name: "Build stages" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /log/ })).not.toBeInTheDocument();
  });
});
