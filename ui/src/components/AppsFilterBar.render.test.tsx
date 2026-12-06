import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { makeAdminApp } from "@/test-utils/fixtures";
import type { SortKey } from "@/lib/appsOverview";
import AppsFilterBar from "./AppsFilterBar";

const COUNTS = { all: 2, failed: 0, in_progress: 0, running: 1, sleeping: 1 };

function renderBar(props: Partial<Parameters<typeof AppsFilterBar>[0]> = {}) {
  const handlers = {
    onSearch: vi.fn(),
    onCategory: vi.fn(),
    onOwners: vi.fn(),
    onTags: vi.fn(),
    onSort: vi.fn(),
  };
  const apps = [
    makeAdminApp({ id: "1", state: "sleeping", owner_groups: ["team-b"], tags: ["dev"] }),
    makeAdminApp({ id: "2", owner_groups: ["team-a", "team-b"], tags: ["prod", "dev"] }),
  ];
  render(
    <AppsFilterBar
      apps={apps}
      search=""
      counts={COUNTS}
      category={null}
      owners={[]}
      tags={[]}
      sort="attention"
      sortOptions={["attention", "name", "deployed"] as SortKey[]}
      {...handlers}
      {...props}
    />,
  );
  return handlers;
}

describe("AppsFilterBar", () => {
  it("always shows the search, the state filter, Owner, Tags and the sort", () => {
    renderBar();
    expect(screen.getByPlaceholderText("Name, repo or tag")).toBeVisible();
    expect(screen.getByRole("group", { name: "Filter by state" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Owner: any" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Tags: any" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sort: Needs attention first" })).toHaveTextContent(
      "Needs attention first",
    );
  });

  it("reports typing and clears the search", () => {
    const h = renderBar({ search: "sal" });
    fireEvent.change(screen.getByLabelText("Filter apps by name, repository or tag"), {
      target: { value: "sales" },
    });
    expect(h.onSearch).toHaveBeenCalledWith("sales");
    fireEvent.click(screen.getByRole("button", { name: "Clear search" }));
    expect(h.onSearch).toHaveBeenLastCalledWith("");
  });

  it("offers the loaded apps' owner groups, sorted and de-duplicated", () => {
    const h = renderBar();
    fireEvent.click(screen.getByRole("button", { name: "Owner: any" }));
    const menu = screen.getByRole("menu");
    expect(within(menu).getAllByRole("menuitemcheckbox").map((i) => i.textContent)).toEqual([
      "team-a",
      "team-b",
    ]);
    fireEvent.click(within(menu).getByRole("menuitemcheckbox", { name: "team-b" }));
    expect(h.onOwners).toHaveBeenCalledWith(["team-b"]);
  });

  it("toggles tags off again, and Any clears them", () => {
    const h = renderBar({ tags: ["dev", "gone"] });
    fireEvent.click(screen.getByRole("button", { name: "Tags: 2 selected" }));
    const menu = screen.getByRole("menu");
    // a selected tag no app has any more stays listed, so it can be cleared
    expect(within(menu).getAllByRole("menuitemcheckbox").map((i) => i.textContent)).toEqual([
      "dev",
      "gone",
      "prod",
    ]);
    expect(within(menu).getByRole("menuitemcheckbox", { name: "dev" })).toHaveAttribute(
      "aria-checked",
      "true",
    );
    fireEvent.click(within(menu).getByRole("menuitemcheckbox", { name: "dev" }));
    expect(h.onTags).toHaveBeenLastCalledWith(["gone"]);
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Any" }));
    expect(h.onTags).toHaveBeenLastCalledWith([]);
  });

  it("names the one selected owner in its button", () => {
    renderBar({ owners: ["team-a"] });
    expect(screen.getByRole("button", { name: "Owner: team-a" })).toBeInTheDocument();
  });

  it("sorts by the picked key", () => {
    const h = renderBar();
    fireEvent.click(screen.getByRole("button", { name: "Sort: Needs attention first" }));
    const items = within(screen.getByRole("menu")).getAllByRole("menuitemradio");
    expect(items.map((i) => i.textContent)).toEqual([
      "Needs attention first",
      "Name",
      "Recently deployed",
    ]);
    fireEvent.click(items[2]);
    expect(h.onSort).toHaveBeenCalledWith("deployed");
  });

  it("says so when there are no tags to pick", () => {
    renderBar({ apps: [], counts: { all: 0, failed: 0, in_progress: 0, running: 0, sleeping: 0 } });
    fireEvent.click(screen.getByRole("button", { name: "Tags: any" }));
    expect(screen.getByText("No tags")).toBeInTheDocument();
  });
});
