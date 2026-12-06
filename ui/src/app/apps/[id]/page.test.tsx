import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { useSyncExternalStore } from "react";
import AppDetail from "./page";
import { makeApp, makeMe, makeScan } from "@/test-utils/fixtures";
import type { AppOut, Me } from "@/lib/types";

// the URL's query string, as a tiny store the router mock writes to
let search = "";
const listeners = new Set<() => void>();
const replace = vi.fn((url: string) => {
  search = url.includes("?") ? url.slice(url.indexOf("?")) : "";
  listeners.forEach((l) => l());
});
vi.mock("next/navigation", () => ({
  useParams: () => ({ id: "a1" }),
  usePathname: () => "/apps/a1",
  useRouter: () => ({ replace, push: replace }),
  useSearchParams: () => {
    const s = useSyncExternalStore(
      (l) => {
        listeners.add(l);
        return () => listeners.delete(l);
      },
      () => search,
    );
    return new URLSearchParams(s);
  },
}));

// each tab has its own tests; stubs keep this one about the page shell
vi.mock("@/components/detail/OverviewTab", () => ({
  default: ({ onRolledBack, readOnly }: { onRolledBack: (m: string) => void; readOnly: boolean }) => (
    <button onClick={() => onRolledBack("rolling back to build b0")}>
      overview-tab{readOnly ? " read-only" : ""}
    </button>
  ),
}));
vi.mock("@/components/detail/MetricsTab", () => ({ default: () => <div>metrics-tab</div> }));
vi.mock("@/components/detail/AnalyticsTab", () => ({ default: () => <div>analytics-tab</div> }));
vi.mock("@/components/detail/LogsTab", () => ({ default: () => <div>logs-tab</div> }));
vi.mock("@/components/detail/BuildsTab", () => ({
  default: ({ onRolledBack }: { onRolledBack: (m: string) => void }) => (
    <button onClick={() => onRolledBack("rolling back to build b1")}>builds-tab</button>
  ),
}));
vi.mock("@/components/detail/SecurityTab", () => ({ default: () => <div>security-tab</div> }));
vi.mock("@/components/detail/SecretsTab", () => ({
  default: ({ onSaved }: { onSaved: () => void }) => <button onClick={onSaved}>secrets-tab</button>,
}));
vi.mock("@/components/detail/SharingTab", () => ({
  default: ({ onSaved }: { onSaved: () => void }) => <button onClick={onSaved}>sharing-tab</button>,
}));
vi.mock("@/components/CreateAppDialog", () => ({
  default: ({ source, onClose }: { source: AppOut; onClose: () => void }) => (
    <button onClick={onClose}>clone-dialog {source.slug}</button>
  ),
}));
vi.mock("@/components/detail/SettingsTab", () => ({
  default: ({ onSaved }: { onSaved: (m: string) => void }) => (
    <button onClick={() => onSaved("settings saved")}>settings-tab</button>
  ),
}));

const mutate = vi.fn();
const deployApp = vi.fn();
const rebootApp = vi.fn();
const requestScan = vi.fn();
const wakeApp = vi.fn();
let appState: { data?: AppOut; error?: Error; isLoading: boolean };
let me: Me | undefined;
vi.mock("@/lib/api", () => ({
  useApp: () => ({ ...appState, mutate }),
  useMe: () => ({ data: me }),
  deployApp: (...a: unknown[]) => deployApp(...a),
  rebootApp: (...a: unknown[]) => rebootApp(...a),
  requestScan: (...a: unknown[]) => requestScan(...a),
  wakeApp: (...a: unknown[]) => wakeApp(...a),
}));

const button = (name: RegExp | string) => screen.getByRole("button", { name });
const openMenu = () => fireEvent.click(button("More actions"));
const menuItem = (name: RegExp | string) => screen.getByRole("menuitem", { name });

beforeEach(() => {
  for (const fn of [mutate, deployApp, rebootApp, requestScan, wakeApp]) fn.mockReset().mockResolvedValue({});
  replace.mockClear();
  search = "";
  appState = { data: makeApp(), isLoading: false };
  me = makeMe();
});

describe("AppDetail states", () => {
  it("shows a skeleton while loading", () => {
    appState = { isLoading: true };
    const { container } = render(<AppDetail />);
    expect(container.querySelector(".MuiSkeleton-root")).toBeInTheDocument();
  });

  it("shows not-found errors with a way back", () => {
    appState = { isLoading: false, error: new Error("404") };
    render(<AppDetail />);
    expect(screen.getByText("app not found (404)")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /back to apps/i })).toHaveAttribute("href", "/");
  });

  it("shows a breadcrumb, the heading, the facts line and the app error", () => {
    appState = {
      isLoading: false,
      data: makeApp({ allowed_groups: ["team", "ops"], owner_groups: ["data"], error: "build failed: oops" }),
    };
    render(<AppDetail />);
    const crumbs = screen.getByRole("navigation", { name: "breadcrumb" });
    expect(within(crumbs).getByRole("link", { name: "Apps" })).toHaveAttribute("href", "/");
    expect(within(crumbs).getByText("my-app")).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("heading", { level: 1, name: "my-app" })).toBeInTheDocument();
    const facts = screen.getByTestId("app-facts");
    expect(within(facts).getByRole("link", { name: "my-app.example.com" })).toHaveAttribute(
      "href",
      "https://my-app.example.com",
    );
    expect(facts).toHaveTextContent("Streamlit · Python 3.12");
    expect(facts).toHaveTextContent("private · team, ops");
    expect(facts).toHaveTextContent("owned by data");
    expect(screen.getByText("build failed: oops")).toBeInTheDocument();
    expect(button("overview-tab")).toBeInTheDocument();
  });

  it("describes static, python, public and private apps in the facts line", () => {
    appState = { isLoading: false, data: makeApp({ app_type: "static", python_version: null, public: true }) };
    const { rerender } = render(<AppDetail />);
    const facts = () => screen.getByTestId("app-facts");
    expect(facts()).toHaveTextContent("Static site");
    expect(facts()).not.toHaveTextContent("Python");
    expect(facts()).toHaveTextContent("public");
    expect(facts()).toHaveTextContent("owned by admins");

    appState = { isLoading: false, data: makeApp({ app_type: "python", python_version: "3.13" }) };
    rerender(<AppDetail />);
    expect(facts()).toHaveTextContent("Python web app · Python 3.13");
    expect(facts()).toHaveTextContent("private · signed-in users");
  });

  it("shows the URL as plain text while the app can't be opened", () => {
    appState = { isLoading: false, data: makeApp({ state: "building" }) };
    render(<AppDetail />);
    expect(screen.queryByRole("link", { name: "my-app.example.com" })).not.toBeInTheDocument();
    expect(screen.getByText("my-app.example.com")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /open app/i })).not.toBeInTheDocument();
  });

  it("can still open an app whose new build failed or runs while an earlier one serves", () => {
    for (const state of ["build_failed", "building", "deploying"] as const) {
      appState = { isLoading: false, data: makeApp({ state, current_commit: "a".repeat(40) }) };
      const { unmount } = render(<AppDetail />);
      expect(screen.getByRole("link", { name: /open app/i })).toBeInTheDocument();
      expect(screen.getByRole("link", { name: "my-app.example.com" })).toBeInTheDocument();
      unmount();
    }
    appState = { isLoading: false, data: makeApp({ state: "build_failed", current_commit: null }) };
    render(<AppDetail />);
    expect(screen.queryByRole("link", { name: /open app/i })).not.toBeInTheDocument();
  });

  it("says when the app is pinned, and what a redeploy does then", () => {
    appState = {
      isLoading: false,
      data: makeApp({ pinned_commit: "c0ffee".repeat(6) + "c0fe", current_build_id: "b1" }),
    };
    render(<AppDetail />);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Pinned to commit c0ffeec0ff (build b1)");
    expect(alert).toHaveTextContent("Redeploy it to unpin it and build the head of main");
    expect(button(/redeploy/i)).toHaveAccessibleDescription("Build the head of main and unpin the app");
  });

  it("shows no pinned notice for an app that follows its branch", () => {
    render(<AppDetail />);
    expect(screen.queryByText(/pinned to commit/i)).not.toBeInTheDocument();
    expect(button(/redeploy/i)).toHaveAccessibleDescription("Build the head of main");
  });

  it("reports a rollback from the overview and refreshes", async () => {
    render(<AppDetail />);
    fireEvent.click(button("overview-tab"));
    expect(await screen.findByText("rolling back to build b0")).toBeInTheDocument();
    expect(mutate).toHaveBeenCalledTimes(1);
  });

  it("reports a rollback from the Builds tab and refreshes", async () => {
    render(<AppDetail />);
    fireEvent.click(screen.getByRole("tab", { name: "Builds" }));
    fireEvent.click(button("builds-tab"));
    expect(await screen.findByText("rolling back to build b1")).toBeInTheDocument();
    expect(mutate).toHaveBeenCalledTimes(1);
  });
});

describe("AppDetail actions", () => {
  it("opens a running app in a new tab", () => {
    render(<AppDetail />);
    const open = screen.getByRole("link", { name: /open app/i });
    expect(open).toHaveAttribute("href", "https://my-app.example.com");
    expect(open).toHaveAttribute("target", "_blank");
  });

  it("redeploys, reboots and rescans, refreshing after each", async () => {
    appState = { isLoading: false, data: makeApp({ current_build_id: "b1", latest_scan: makeScan() }) };
    render(<AppDetail />);
    expect(screen.queryByRole("button", { name: /wake now/i })).not.toBeInTheDocument();

    fireEvent.click(button(/redeploy/i));
    expect(await screen.findByText("redeploy scheduled")).toBeInTheDocument();
    openMenu();
    fireEvent.click(menuItem(/reboot/i));
    expect(await screen.findByText("reboot scheduled")).toBeInTheDocument();
    openMenu();
    fireEvent.click(menuItem(/rescan/i));
    expect(await screen.findByText("scan scheduled")).toBeInTheDocument();

    expect(deployApp).toHaveBeenCalledWith("a1");
    expect(rebootApp).toHaveBeenCalledWith("a1");
    expect(requestScan).toHaveBeenCalledWith("a1");
    expect(mutate).toHaveBeenCalledTimes(3);
  });

  it("wakes a sleeping app, which can also be opened", async () => {
    appState = { isLoading: false, data: makeApp({ state: "sleeping" }) };
    render(<AppDetail />);
    expect(screen.getByRole("link", { name: /open app/i })).toHaveAttribute("href", "https://my-app.example.com");
    openMenu();
    expect(menuItem(/reboot/i)).toHaveAttribute("aria-disabled", "true");
    fireEvent.keyDown(screen.getByRole("menu"), { key: "Escape" });
    fireEvent.click(button(/wake now/i));
    expect(await screen.findByText("waking up")).toBeInTheDocument();
    expect(wakeApp).toHaveBeenCalledWith("a1");
  });

  it("disables actions that don't apply and reports failures", async () => {
    deployApp.mockRejectedValue(new Error("already building"));
    appState = {
      isLoading: false,
      data: makeApp({ state: "building", current_build_id: "b1", latest_scan: makeScan({ status: "running" }) }),
    };
    render(<AppDetail />);
    openMenu();
    expect(menuItem(/rescan/i)).toHaveAttribute("aria-disabled", "true");
    expect(menuItem(/reboot/i)).toHaveAttribute("aria-disabled", "true");
    expect(menuItem(/deploy a commit/i)).toHaveAttribute("aria-disabled", "true");
    fireEvent.keyDown(screen.getByRole("menu"), { key: "Escape" });

    fireEvent.click(button(/redeploy/i));
    expect(await screen.findByText("already building")).toBeInTheDocument();
    expect(mutate).not.toHaveBeenCalled();
  });

  it("can't rescan before the first build", () => {
    render(<AppDetail />);
    openMenu();
    expect(menuItem(/rescan/i)).toHaveAttribute("aria-disabled", "true");
  });

  it("deploys a given commit, which takes a full commit id", async () => {
    render(<AppDetail />);
    openMenu();
    fireEvent.click(menuItem(/deploy a commit/i));
    const dialog = screen.getByRole("dialog", { name: "Deploy a commit" });
    expect(dialog).toHaveTextContent("pinned to it");
    const deploy = within(dialog).getByRole("button", { name: "Deploy" });
    expect(deploy).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("Commit"), { target: { value: "abc123" } });
    expect(within(dialog).getByText("a full 40-character commit id")).toBeInTheDocument();
    expect(deploy).toBeDisabled();
    const sha = "ABCDEF0123".repeat(4);
    fireEvent.change(within(dialog).getByLabelText("Commit"), { target: { value: ` ${sha} ` } });
    fireEvent.click(deploy);
    expect(await screen.findByText("deploy of commit abcdef0123ab scheduled")).toBeInTheDocument();
    expect(deployApp).toHaveBeenCalledWith("a1", sha.toLowerCase());
    expect(screen.queryByRole("dialog", { name: "Deploy a commit" })).not.toBeInTheDocument();
  });

  it("cancels deploying a commit", () => {
    render(<AppDetail />);
    openMenu();
    fireEvent.click(menuItem(/deploy a commit/i));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" }));
    expect(deployApp).not.toHaveBeenCalled();
  });

  it("opens the create dialog as a clone of the app", () => {
    render(<AppDetail />);
    expect(screen.queryByText(/clone-dialog/)).not.toBeInTheDocument();
    openMenu();
    fireEvent.click(menuItem(/clone/i));
    fireEvent.click(screen.getByText("clone-dialog my-app"));
    expect(screen.queryByText(/clone-dialog/)).not.toBeInTheDocument();
  });
});

describe("AppDetail tabs", () => {
  it("switches between tabs, and puts the tab in the URL", () => {
    render(<AppDetail />);
    for (const [tab, content] of [
      ["Metrics", "metrics-tab"],
      ["Analytics", "analytics-tab"],
      ["Logs", "logs-tab"],
      ["Builds", "builds-tab"],
      ["Security", "security-tab"],
      ["Overview", "overview-tab"],
    ]) {
      fireEvent.click(screen.getByRole("tab", { name: tab }));
      expect(screen.getByText(content)).toBeInTheDocument();
      expect(screen.getByRole("tab", { name: tab })).toHaveAttribute("aria-selected", "true");
    }
    expect(replace).toHaveBeenCalledWith("/apps/a1?tab=builds", { scroll: false });
    expect(replace).toHaveBeenLastCalledWith("/apps/a1", { scroll: false });
  });

  it("opens the tab the URL names", () => {
    search = "?tab=builds";
    render(<AppDetail />);
    expect(screen.getByRole("tab", { name: "Builds" })).toHaveAttribute("aria-selected", "true");
    expect(button("builds-tab")).toBeInTheDocument();
    act(() => replace("/apps/a1?tab=Settings"));
    expect(button("settings-tab")).toBeInTheDocument();
  });

  it("falls back to the overview for an unknown tab or one the user can't see", () => {
    search = "?tab=nope";
    const { unmount } = render(<AppDetail />);
    expect(screen.getByRole("tab", { name: "Overview" })).toHaveAttribute("aria-selected", "true");
    unmount();
    search = "?tab=settings";
    me = makeMe({ role: "viewer" });
    render(<AppDetail />);
    expect(screen.getByRole("tab", { name: "Overview" })).toHaveAttribute("aria-selected", "true");
  });

  it.each([
    ["Secrets", /secrets-tab/, "secrets saved — app restarting", 0],
    ["Sharing", /sharing-tab/, "sharing updated", 1],
    ["Settings", /settings-tab/, "settings saved", 1],
  ])("%s tab saves show a snackbar", async (tab, stub, message, refreshes) => {
    render(<AppDetail />);
    fireEvent.click(screen.getByRole("tab", { name: tab }));
    fireEvent.click(button(stub));
    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(mutate).toHaveBeenCalledTimes(refreshes);
  });

  it("badges the Security tab with the latest scan's high and critical findings", () => {
    appState = { isLoading: false, data: makeApp({ latest_scan: makeScan({ high_count: 2, critical_count: 1 }) }) };
    const { rerender } = render(<AppDetail />);
    expect(screen.getByRole("tab", { name: "Security 3 high" })).toBeInTheDocument();
    expect(screen.getByTestId("security-badge")).toHaveTextContent("3 high");

    appState = { isLoading: false, data: makeApp({ latest_scan: makeScan({ high_count: 0, critical_count: 0 }) }) };
    rerender(<AppDetail />);
    expect(screen.queryByTestId("security-badge")).not.toBeInTheDocument();

    // a scan still running, or none: no badge
    appState = { isLoading: false, data: makeApp({ latest_scan: makeScan({ status: "running" }) }) };
    rerender(<AppDetail />);
    expect(screen.queryByTestId("security-badge")).not.toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Security" })).toBeInTheDocument();
  });

  it("gives viewers a read-only page: Open app only", () => {
    me = makeMe({ role: "viewer" });
    render(<AppDetail />);
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual([
      "Overview",
      "Metrics",
      "Analytics",
      "Logs",
      "Builds",
      "Security",
    ]);
    expect(screen.getByRole("link", { name: /open app/i })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /redeploy/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "More actions" })).not.toBeInTheDocument();
    expect(button("overview-tab read-only")).toBeInTheDocument();
  });

  it("hides the Secrets tab for static sites", () => {
    appState = { isLoading: false, data: makeApp({ app_type: "static" }) };
    render(<AppDetail />);
    expect(screen.queryByRole("tab", { name: "Secrets" })).not.toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Settings" })).toBeInTheDocument();
  });
});
