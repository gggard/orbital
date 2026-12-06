import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import AppsOverview, {
  APPS_AND_ACTIVITY_LAYOUT,
  AppsListBody,
  fleetSummary,
  MAX_FOLLOWED_BUILDS,
} from "./page";
import type { AdminAppOut } from "@/lib/types";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

// the data hooks of the page (AppsOverview test below); the rest stays real
const hooks = vi.hoisted(() => ({
  apps: [] as unknown[],
  me: { role: "viewer", can_create: false } as Record<string, unknown>,
  overview: undefined as unknown,
  buildLogs: vi.fn(),
}));
vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  useApps: () => ({ data: hooks.apps, error: undefined, isLoading: false }),
  useMe: () => ({ data: hooks.me }),
  useAdminOverview: () => ({ data: hooks.overview }),
  useBuildLogs: (...args: unknown[]) => {
    hooks.buildLogs(...args);
    return { data: undefined };
  },
  useActivity: () => ({ data: [], isLoading: false }),
}));

function app(overrides: Partial<AdminAppOut>): AdminAppOut {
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
    cpu: null,
    mem: null,
    restarts: null,
    cpu_series: [],
    mem_series: [],
    ...overrides,
  };
}

const noop = () => {};

describe("AppsListBody", () => {
  it("shows skeletons while loading", () => {
    const { container } = render(
      <AppsListBody
        loading
        allApps={[]}
        filteredApps={[]}
        canCreate={false}
        view="cards"
        readOnly={false}
        onCreate={noop}
        onClearFilters={noop}
        onAction={noop}
      />,
    );
    expect(container.querySelectorAll(".MuiSkeleton-root")).toHaveLength(3);
  });

  it("invites creators to deploy their first app when there are none", () => {
    render(
      <AppsListBody
        loading={false}
        allApps={[]}
        filteredApps={[]}
        canCreate
        view="cards"
        readOnly={false}
        onCreate={noop}
        onClearFilters={noop}
        onAction={noop}
      />,
    );
    expect(screen.getByText(/deploy your first streamlit app/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /deploy your first app/i })).toBeInTheDocument();
  });

  it("tells viewers nothing is shared when there are no apps", () => {
    render(
      <AppsListBody
        loading={false}
        allApps={[]}
        filteredApps={[]}
        canCreate={false}
        view="cards"
        readOnly
        onCreate={noop}
        onClearFilters={noop}
        onAction={noop}
      />,
    );
    expect(screen.getByText(/no apps are shared with your groups/i)).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("offers to clear filters when they exclude every app", () => {
    render(
      <AppsListBody
        loading={false}
        allApps={[app({})]}
        filteredApps={[]}
        canCreate={false}
        view="cards"
        readOnly={false}
        onCreate={noop}
        onClearFilters={noop}
        onAction={noop}
      />,
    );
    expect(screen.getByText("No apps match these filters.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Clear filters" })).toBeInTheDocument();
  });

  it("renders a table when the view is 'table'", () => {
    render(
      <AppsListBody
        loading={false}
        allApps={[app({})]}
        filteredApps={[app({ slug: "my-app" })]}
        canCreate={false}
        view="table"
        readOnly={false}
        onCreate={noop}
        onClearFilters={noop}
        onAction={noop}
      />,
    );
    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(screen.getByText("my-app")).toBeInTheDocument();
  });

  it("renders cards when the view is 'cards'", () => {
    render(
      <AppsListBody
        loading={false}
        allApps={[app({})]}
        filteredApps={[app({ slug: "my-app" })]}
        canCreate={false}
        view="cards"
        readOnly={false}
        onCreate={noop}
        onClearFilters={noop}
        onAction={noop}
      />,
    );
    expect(screen.getByText("my-app")).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("shows a restart badge on cards only when restarts > 0", () => {
    const { rerender } = render(
      <AppsListBody
        loading={false}
        allApps={[app({})]}
        filteredApps={[app({ slug: "healthy", restarts: 0 })]}
        canCreate={false}
        view="cards"
        readOnly={false}
        onCreate={noop}
        onClearFilters={noop}
        onAction={noop}
      />,
    );
    expect(screen.queryByText(/⟳/)).not.toBeInTheDocument();

    rerender(
      <AppsListBody
        loading={false}
        allApps={[app({})]}
        filteredApps={[app({ slug: "flaky", restarts: 5 })]}
        canCreate={false}
        view="cards"
        readOnly={false}
        onCreate={noop}
        onClearFilters={noop}
        onAction={noop}
      />,
    );
    expect(screen.getByText("⟳ 5 restarts")).toBeInTheDocument();
  });

  it("shows a Restarts column in the table view", () => {
    render(
      <AppsListBody
        loading={false}
        allApps={[app({})]}
        filteredApps={[app({ slug: "flaky", restarts: 3 })]}
        canCreate={false}
        view="table"
        readOnly={false}
        onCreate={noop}
        onClearFilters={noop}
        onAction={noop}
      />,
    );
    expect(screen.getByRole("columnheader", { name: "Restarts" })).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();
  });

  const body = (
    filteredApps: AdminAppOut[],
    props: Partial<Parameters<typeof AppsListBody>[0]> = {},
  ) =>
    render(
      <AppsListBody
        loading={false}
        allApps={filteredApps}
        filteredApps={filteredApps}
        canCreate={false}
        view="cards"
        readOnly={false}
        onCreate={noop}
        onClearFilters={noop}
        onAction={noop}
        {...props}
      />,
    );
  const sectionTitles = () =>
    screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
  const cardSlugs = (testId: string) =>
    screen.getAllByTestId(testId).map((c) => within(c).getByRole("heading").textContent);

  it("puts failed and in-progress apps in Needs attention, above Running and Sleeping", () => {
    body([
      app({ id: "1", slug: "zzz-running", state: "running" }),
      app({ id: "2", slug: "sleepy", state: "sleeping" }),
      app({ id: "3", slug: "building", state: "building" }),
      app({ id: "4", slug: "broken", state: "build_failed", error: "boom" }),
      app({ id: "5", slug: "aaa-running", state: "running" }),
    ]);
    expect(sectionTitles()).toEqual(["Needs attention · 2", "Running · 2", "Sleeping · 1"]);
    expect(cardSlugs("attention-card")).toEqual(["broken", "building"]); // failed first
    expect(cardSlugs("app-card")).toEqual(["aaa-running", "zzz-running", "sleepy"]);
  });

  it("leaves out empty sections", () => {
    body([app({ id: "1", state: "running" })]);
    expect(sectionTitles()).toEqual(["Running · 1"]);
  });

  it("with another sort, lists the apps that need no attention as one section in that order", () => {
    body(
      [
        app({ id: "1", slug: "b", state: "sleeping", deployed_at: "2026-12-03T00:00:00Z" }),
        app({ id: "2", slug: "a", state: "running", deployed_at: "2026-11-03T00:00:00Z" }),
        app({ id: "3", slug: "c", state: "deploy_failed" }),
      ],
      { sort: "deployed" },
    );
    expect(sectionTitles()).toEqual(["Needs attention · 1", "Running and sleeping · 2"]);
    expect(cardSlugs("app-card")).toEqual(["b", "a"]);
  });

  it("sorts the table too, with a Deployed column", () => {
    body(
      [
        app({ id: "1", slug: "b-run", current_commit: "f2777fb000", deployed_at: null }),
        app({ id: "2", slug: "a-fail", state: "build_failed" }),
      ],
      { view: "table" },
    );
    const rows = screen.getAllByRole("row").slice(1);
    expect(rows.map((r) => within(r).getAllByRole("link")[0].textContent)).toEqual([
      "a-fail",
      "b-run",
    ]);
    expect(screen.getByRole("columnheader", { name: "Deployed" })).toBeInTheDocument();
    expect(within(rows[1]).getByText("main · f2777fb")).toBeInTheDocument();
  });

  it("stops reading build logs past a few building apps", () => {
    const many = Array.from({ length: MAX_FOLLOWED_BUILDS + 1 }, (_, i) =>
      app({ id: `b${i}`, slug: `b${i}`, state: "building", current_build_id: `build${i}` }),
    );
    hooks.buildLogs.mockClear();
    const { unmount } = body(many);
    expect(hooks.buildLogs.mock.calls.every(([, buildId]) => buildId === null)).toBe(true);
    unmount();
    hooks.buildLogs.mockClear();
    body(many.slice(1));
    expect(hooks.buildLogs).toHaveBeenCalledWith("b1", "build1");
  });

  it("renders a fleet of hundreds", () => {
    const fleet = Array.from({ length: 300 }, (_, i) =>
      app({
        id: String(i),
        slug: `app-${String(i).padStart(3, "0")}`,
        state: i % 50 === 0 ? "build_failed" : "running",
      }),
    );
    body(fleet, { showMetrics: true });
    expect(screen.getAllByTestId("attention-card")).toHaveLength(6);
    expect(screen.getAllByTestId("app-card")).toHaveLength(294);
  });
});

describe("fleetSummary", () => {
  it("counts the apps, and adds the fleet's usage when known (admins)", () => {
    expect(fleetSummary(1, null)).toBe("1 app");
    expect(fleetSummary(7, null)).toBe("7 apps");
    expect(fleetSummary(7, { cpu: 0.7, mem: 1.17 * 2 ** 30 })).toBe(
      "7 apps · fleet using 700m CPU and 1.17 GiB memory",
    );
  });
});

describe("the apps page layout", () => {
  it("puts the activity rail beside the apps only on wide screens", () => {
    // beside them on a laptop (1280px), the table's last columns didn't fit
    expect(APPS_AND_ACTIVITY_LAYOUT.gridTemplateColumns).toEqual({
      xs: "1fr",
      xl: "1fr 300px",
    });
  });

  it("keeps each app's figures and date on one line in the table", () => {
    const wide = app({ tags: ["finance", "weekly"], cpu: 0.123, mem: 2 ** 28, restarts: 2 });
    render(
      <AppsListBody
        loading={false}
        allApps={[wide]}
        filteredApps={[wide]}
        canCreate={false}
        view="table"
        readOnly={false}
        onCreate={noop}
        onClearFilters={noop}
        onAction={noop}
      />,
    );
    expect(screen.getByText("finance")).toBeInTheDocument();
    const cells = screen.getAllByRole("cell");
    // CPU, memory and restarts: the cells before the last
    for (const cell of cells.slice(-4, -1)) expect(cell).toHaveStyle({ whiteSpace: "nowrap" });
    // the date may go to a second line (a long branch name), but neither
    // "branch · sha" nor the time breaks
    const parts = [...cells.at(-1)!.querySelectorAll("p > span")];
    expect(parts.length).toBeGreaterThan(0);
    for (const part of parts) expect(part).toHaveStyle({ whiteSpace: "nowrap" });
  });
});

describe("AppsOverview", () => {
  beforeEach(() => {
    hooks.me = { role: "viewer", can_create: false };
    hooks.overview = undefined;
  });
  afterEach(() => window.history.replaceState(null, "", "/"));

  const FLEET = () => [
    app({ id: "1", slug: "sales-dashboard", tags: ["finance"], owner_groups: ["data-science"] }),
    app({ id: "2", slug: "handbook", state: "sleeping", tags: ["docs"], owner_groups: ["platform"] }),
    app({
      id: "3",
      slug: "forecast",
      state: "build_failed",
      error: "pip failed",
      owner_groups: ["data-science"],
    }),
  ];
  const cardHeadings = () =>
    screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent);

  it("lists the user's apps, as cards or as a table, and keeps the view in the URL", () => {
    hooks.apps = [app({ slug: "sales-dashboard", tags: ["finance"] })];
    render(<AppsOverview />);
    expect(screen.getByRole("heading", { name: "Apps" })).toBeInTheDocument();
    expect(screen.getByText("1 app")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "sales-dashboard" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "table" }));
    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "sales-dashboard" })).toBeInTheDocument();
    expect(window.location.search).toBe("?view=table");
  });

  it("filters by state from the segmented control, and the URL keeps it", () => {
    hooks.apps = FLEET();
    render(<AppsOverview />);
    expect(screen.getByRole("button", { name: "Failed 1" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Running 1" }));
    expect(window.location.search).toBe("?state=running");
    expect(cardHeadings()).toEqual(["sales-dashboard"]);
    // Back
    act(() => {
      window.history.replaceState(null, "", "/");
      window.dispatchEvent(new PopStateEvent("popstate"));
    });
    expect(cardHeadings()).toEqual(["forecast", "sales-dashboard", "handbook"]);
  });

  it("restores filters, sort and view from the URL (a reload)", () => {
    hooks.apps = FLEET();
    window.history.replaceState(null, "", "/?owner=data-science&sort=name&q=sales");
    render(<AppsOverview />);
    expect(screen.getByRole("button", { name: "Owner: data-science" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sort: Name" })).toBeInTheDocument();
    expect(screen.getByLabelText("Filter apps by name, repository or tag")).toHaveValue("sales");
    expect(cardHeadings()).toEqual(["sales-dashboard"]);
    // the counts follow the other filters
    expect(screen.getByRole("button", { name: "All 1" })).toBeInTheDocument();
  });

  it("searches as you type without a history entry per keystroke, and clears filters", () => {
    hooks.apps = FLEET();
    render(<AppsOverview />);
    const length = window.history.length;
    const field = screen.getByLabelText("Filter apps by name, repository or tag");
    fireEvent.change(field, { target: { value: "doc" } });
    fireEvent.change(field, { target: { value: "docs" } });
    expect(window.location.search).toBe("?q=docs");
    expect(window.history).toHaveLength(length);
    expect(cardHeadings()).toEqual(["handbook"]);
    fireEvent.change(field, { target: { value: "nothing-matches" } });
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(window.location.search).toBe("");
    expect(field).toHaveValue("");
    expect(cardHeadings()).toHaveLength(3);
  });

  it("gives viewers the same layout without write actions or metrics", () => {
    hooks.apps = FLEET();
    render(<AppsOverview />);
    expect(screen.getByRole("heading", { name: /Needs attention/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View build log" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Redeploy" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New app" })).not.toBeInTheDocument();
    expect(screen.queryByText(/CPU/)).not.toBeInTheDocument();
    expect(screen.getByText("3 apps")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Sort: Needs attention first" }));
    expect(screen.queryByRole("menuitemradio", { name: "CPU usage" })).not.toBeInTheDocument();
  });

  it("ignores a metrics sort in the URL for a role without metrics", () => {
    hooks.apps = FLEET();
    window.history.replaceState(null, "", "/?sort=cpu");
    render(<AppsOverview />);
    expect(screen.getByRole("button", { name: "Sort: Needs attention first" })).toBeInTheDocument();
  });

  it("gives creators Redeploy and New app", () => {
    hooks.apps = FLEET();
    hooks.me = { role: "creator", can_create: true };
    render(<AppsOverview />);
    expect(screen.getByRole("button", { name: "Redeploy" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New app" })).toBeInTheDocument();
  });

  it("gives admins the fleet's usage, the metric sorts and the figures on cards", () => {
    hooks.me = { role: "admin", can_create: true };
    hooks.overview = {
      apps: FLEET().map((a) => ({ ...a, cpu: 0.2, mem: 2 ** 28 })),
      totals: { cpu: 0.7, mem: 1.17 * 2 ** 30 },
      network_policy: null,
    };
    render(<AppsOverview />);
    expect(
      screen.getByText("3 apps · fleet using 700m CPU and 1.17 GiB memory"),
    ).toBeInTheDocument();
    expect(screen.getAllByText("200m").length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "Sort: Needs attention first" }));
    expect(screen.getByRole("menuitemradio", { name: "CPU usage" })).toBeInTheDocument();
  });
});
