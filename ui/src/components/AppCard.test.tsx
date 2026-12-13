import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { makeAdminApp } from "@/test-utils/fixtures";
import AppCard from "./AppCard";

const SHA = "3b7aa12f00ddc0ffee00000000000000000000aa";

describe("AppCard", () => {
  it("links the slug to the app's page", () => {
    render(<AppCard app={makeAdminApp({ id: "app1" })} showMetrics={false} />);
    const link = screen.getByRole("link", { name: "my-app" });
    expect(link).toHaveAttribute("href", "/apps/app1");
    expect(screen.getByRole("heading", { name: "my-app" })).toContainElement(link);
  });

  it("labels the state dot for screen readers", () => {
    render(<AppCard app={makeAdminApp({ state: "sleeping" })} showMetrics={false} />);
    expect(screen.getByRole("img", { name: "state: sleeping" })).toBeInTheDocument();
  });

  it("shows the type, and the private and pinned marks", () => {
    const { rerender } = render(
      <AppCard app={makeAdminApp({ app_type: "python", public: true })} showMetrics={false} />,
    );
    expect(screen.getByText("Python")).toBeInTheDocument();
    expect(screen.queryByText(/private/)).not.toBeInTheDocument();
    expect(screen.queryByText(/pinned/)).not.toBeInTheDocument();
    rerender(
      <AppCard
        app={makeAdminApp({ app_type: "static", public: false, pinned_commit: SHA })}
        showMetrics={false}
      />,
    );
    expect(screen.getByText(/Static/)).toHaveTextContent("Static · private · pinned");
  });

  it("says what's deployed: branch, short sha and when", () => {
    render(
      <AppCard
        app={makeAdminApp({
          branch: "main",
          current_commit: SHA,
          deployed_at: new Date(Date.now() - 2 * 3600_000).toISOString(),
        })}
        showMetrics={false}
      />,
    );
    const line = screen.getByText(/3b7aa12/);
    expect(line).toHaveTextContent("main · 3b7aa12 · deployed 2 h ago");
    expect(line.querySelector("time")).toBeInTheDocument();
  });

  it("hides the parts it doesn't know", () => {
    const { rerender } = render(
      <AppCard app={makeAdminApp({ branch: "dev", current_commit: null, deployed_at: null })} showMetrics={false} />,
    );
    expect(screen.getByText("dev · not deployed yet")).toBeInTheDocument();
    rerender(
      <AppCard app={makeAdminApp({ branch: "dev", current_commit: SHA, deployed_at: null })} showMetrics={false} />,
    );
    expect(screen.getByText(/^dev/)).toHaveTextContent(/^dev · 3b7aa12$/);
  });

  it("shows CPU and memory with sparklines only when asked (admins)", () => {
    const app = makeAdminApp({ cpu: 0.134, mem: 191 * 2 ** 20, cpu_series: [0.1, 0.2], mem_series: [1, 2] });
    const { rerender } = render(<AppCard app={app} showMetrics={false} />);
    expect(screen.queryByText("134m")).not.toBeInTheDocument();
    rerender(<AppCard app={app} showMetrics />);
    expect(screen.getByText("134m")).toBeInTheDocument();
    expect(screen.getByText("191 MiB")).toBeInTheDocument();
    expect(document.querySelectorAll("svg path")).not.toHaveLength(0);
  });

  it("shows a dash for a metric with no sample yet", () => {
    render(<AppCard app={makeAdminApp({ cpu: null, mem: null })} showMetrics />);
    expect(screen.getAllByText("—")).toHaveLength(2);
  });

  it("shows tags and owner groups", () => {
    render(
      <AppCard
        app={makeAdminApp({ tags: ["finance", "weekly"], owner_groups: ["data-science", "ops"] })}
        showMetrics={false}
      />,
    );
    expect(screen.getByText("finance")).toBeInTheDocument();
    expect(screen.getByText("weekly")).toBeInTheDocument();
    expect(screen.getByText("data-science, ops")).toBeInTheDocument();
  });

  it("shows restarts with the right wording", () => {
    const { rerender } = render(<AppCard app={makeAdminApp({ restarts: 1 })} showMetrics />);
    expect(screen.getByText("⟳ 1 restart")).toBeInTheDocument();
    rerender(<AppCard app={makeAdminApp({ restarts: 3 })} showMetrics />);
    expect(screen.getByText("⟳ 3 restarts")).toBeInTheDocument();
    rerender(<AppCard app={makeAdminApp({ restarts: 0 })} showMetrics />);
    expect(screen.queryByText(/⟳/)).not.toBeInTheDocument();
  });

  it("offers the open link only for an app that serves", () => {
    const { rerender } = render(<AppCard app={makeAdminApp({ state: "running" })} showMetrics={false} />);
    const open = screen.getByRole("link", { name: "Open my-app (new tab)" });
    expect(open).toHaveAttribute("href", "https://my-app.example.com");
    expect(open).toHaveAttribute("target", "_blank");
    rerender(<AppCard app={makeAdminApp({ state: "building" })} showMetrics={false} />);
    expect(screen.queryByRole("link", { name: /Open my-app/ })).not.toBeInTheDocument();
  });

  it("has no write actions (they live on the app's page)", () => {
    render(<AppCard app={makeAdminApp()} showMetrics />);
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("keeps a long slug and many tags on their lines", () => {
    render(
      <AppCard
        app={makeAdminApp({
          slug: "a-very-long-application-slug-that-goes-on-and-on",
          tags: Array.from({ length: 12 }, (_, i) => `tag-${i}`),
        })}
        showMetrics={false}
      />,
    );
    const heading = screen.getByRole("heading", { name: /a-very-long/ });
    expect(heading).toHaveStyle({ whiteSpace: "nowrap", overflow: "hidden" });
    expect(screen.getAllByText(/^tag-/)).toHaveLength(12);
  });
});
