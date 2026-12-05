import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import AppsOverview, { APPS_AND_ACTIVITY_LAYOUT, AppsListBody } from "./page";
import type { AdminAppOut } from "@/lib/types";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

// the data hooks of the page (AppsOverview test below); the rest stays real
const hooks = vi.hoisted(() => ({
  apps: [] as unknown[],
  me: { role: "viewer", can_create: false } as Record<string, unknown>,
}));
vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  useApps: () => ({ data: hooks.apps, error: undefined, isLoading: false }),
  useMe: () => ({ data: hooks.me }),
  useAdminOverview: () => ({ data: undefined }),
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
    // CPU, memory, restarts and the date: the row's last four cells
    for (const cell of cells.slice(-4)) expect(cell).toHaveStyle({ whiteSpace: "nowrap" });
  });
});

describe("AppsOverview", () => {
  it("lists the user's apps, as cards or as a table", () => {
    hooks.apps = [app({ slug: "sales-dashboard", tags: ["finance"] })];
    render(<AppsOverview />);
    expect(screen.getByRole("heading", { name: "Apps" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "sales-dashboard" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "table" }));
    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "sales-dashboard" })).toBeInTheDocument();
  });
});
