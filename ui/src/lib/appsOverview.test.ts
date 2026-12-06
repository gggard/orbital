import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import openapi from "../../openapi.json";
import { makeAdminApp } from "@/test-utils/fixtures";
import {
  CATEGORY_OF,
  countByCategory,
  DEFAULT_QUERY,
  needsAttention,
  parseQuery,
  serializeQuery,
  sortApps,
  stageFromLog,
  stageStatuses,
  statesOf,
  STATE_LABEL,
  useOverviewQuery,
} from "./appsOverview";

describe("state categories", () => {
  it("give every state of the API's enum a category and a label", () => {
    const states = openapi.components.schemas.AppState.enum;
    expect(Object.keys(CATEGORY_OF).sort()).toEqual([...states].sort());
    expect(Object.keys(STATE_LABEL).sort()).toEqual([...states].sort());
  });

  it("put every failure state in Failed and every busy state in progress", () => {
    expect(statesOf("failed").sort()).toEqual(["build_failed", "deploy_failed"]);
    expect(statesOf("in_progress").sort()).toEqual(["building", "created", "deleting", "deploying"]);
    expect(statesOf("running")).toEqual(["running"]);
    expect(statesOf("sleeping")).toEqual(["sleeping"]);
  });

  it("say which states need attention", () => {
    expect(needsAttention("build_failed")).toBe(true);
    expect(needsAttention("building")).toBe(true);
    expect(needsAttention("running")).toBe(false);
    expect(needsAttention("sleeping")).toBe(false);
  });

  it("count apps per category", () => {
    const apps = (["running", "running", "building", "deploy_failed", "created"] as const).map(
      (state, i) => makeAdminApp({ id: String(i), state }),
    );
    expect(countByCategory(apps)).toEqual({
      all: 5,
      failed: 1,
      in_progress: 2,
      running: 2,
      sleeping: 0,
    });
  });
});

describe("sortApps", () => {
  const apps = [
    makeAdminApp({ slug: "b-running", state: "running", cpu: 0.2, mem: 10, deployed_at: "2026-12-01T00:00:00Z" }),
    makeAdminApp({ slug: "a-sleeping", state: "sleeping", cpu: null, mem: 30, deployed_at: null }),
    makeAdminApp({ slug: "c-building", state: "building", cpu: 0.5, mem: null, deployed_at: "2026-12-03T00:00:00Z" }),
    makeAdminApp({ slug: "d-failed", state: "build_failed", cpu: 0.2, mem: 20, deployed_at: "2026-11-01T00:00:00Z" }),
    makeAdminApp({ slug: "a-failed", state: "deploy_failed", cpu: 0.1, mem: 5, deployed_at: "garbage" }),
  ];
  const slugs = (key: Parameters<typeof sortApps>[1]) => sortApps(apps, key).map((a) => a.slug);

  it("puts failed, then in progress, then running, then sleeping first by default", () => {
    expect(slugs("attention")).toEqual(["a-failed", "d-failed", "c-building", "b-running", "a-sleeping"]);
  });

  it("sorts by name", () => {
    expect(slugs("name")).toEqual(["a-failed", "a-sleeping", "b-running", "c-building", "d-failed"]);
  });

  it("sorts the latest deploy first, never-deployed last", () => {
    expect(slugs("deployed")).toEqual(["c-building", "b-running", "d-failed", "a-failed", "a-sleeping"]);
  });

  it("sorts by usage, highest first, missing figures last, ties by name", () => {
    expect(slugs("cpu")).toEqual(["c-building", "b-running", "d-failed", "a-failed", "a-sleeping"]);
    expect(slugs("memory")).toEqual(["a-sleeping", "d-failed", "b-running", "a-failed", "c-building"]);
  });

  it("leaves its input alone", () => {
    const before = apps.map((a) => a.slug);
    sortApps(apps, "name");
    expect(apps.map((a) => a.slug)).toEqual(before);
  });
});

describe("the URL query", () => {
  it("leaves the defaults out", () => {
    expect(serializeQuery(DEFAULT_QUERY)).toBe("");
    expect(parseQuery("")).toEqual(DEFAULT_QUERY);
  });

  it("round-trips every field", () => {
    const query = {
      search: "sales dash",
      category: "failed" as const,
      owners: ["data-science", "ops"],
      tags: ["finance"],
      sort: "deployed" as const,
      view: "table" as const,
    };
    const text = serializeQuery(query);
    expect(text).toBe(
      "?q=sales+dash&state=failed&owner=data-science&owner=ops&tag=finance&sort=deployed&view=table",
    );
    expect(parseQuery(text)).toEqual(query);
  });

  it("ignores values it doesn't know and repeated entries", () => {
    expect(parseQuery("?state=exploded&sort=random&view=grid&owner=a&owner=a&tag=")).toEqual({
      ...DEFAULT_QUERY,
      owners: ["a"],
    });
  });
});

describe("useOverviewQuery", () => {
  afterEach(() => window.history.replaceState(null, "", "/"));

  it("reads the URL, pushes a history entry per change and follows back/forward", () => {
    window.history.replaceState(null, "", "/?state=running");
    const { result } = renderHook(() => useOverviewQuery());
    expect(result.current[0].category).toBe("running");
    const length = window.history.length;

    act(() => result.current[1]({ category: "failed", sort: "name" }));
    expect(window.location.search).toBe("?state=failed&sort=name");
    expect(result.current[0]).toMatchObject({ category: "failed", sort: "name" });
    expect(window.history).toHaveLength(length + 1);

    act(() => result.current[1]({ search: "x" }, { replace: true }));
    expect(window.location.search).toBe("?q=x&state=failed&sort=name");
    expect(window.history).toHaveLength(length + 1);

    // what the browser does on Back
    act(() => {
      window.history.replaceState(null, "", "/?state=sleeping");
      window.dispatchEvent(new PopStateEvent("popstate"));
    });
    expect(result.current[0]).toMatchObject({ category: "sleeping", sort: "attention", search: "" });
  });

  it("writes nothing when nothing changes", () => {
    window.history.replaceState(null, "", "/");
    const { result } = renderHook(() => useOverviewQuery());
    const length = window.history.length;
    act(() => result.current[1]({ view: "cards" }));
    expect(window.history).toHaveLength(length);
    expect(window.location.href).toMatch(/\/$/);
  });
});

describe("build stages", () => {
  it("come from the build log's container markers", () => {
    expect(stageFromLog(undefined)).toBeNull();
    expect(stageFromLog("[no logs available]")).toBeNull();
    expect(stageFromLog("--- fetch ---\n[fetch] cloning")).toBe("fetch");
    expect(
      stageFromLog(
        "--- fetch ---\nok\n--- detect ---\n[detect] x\n--- buildkit --- [unavailable: Bad Request]",
      ),
    ).toBe("detect");
    expect(stageFromLog("--- fetch ---\n--- detect ---\n--- buildkit ---\n#1 DONE")).toBe("build");
    // a line of the repository's output that looks like a marker but isn't one
    expect(stageFromLog("--- fetch ---\n--- tests ---")).toBe("fetch");
  });

  it("say only what is known", () => {
    expect(stageStatuses("created", null)).toEqual({
      fetch: "pending",
      detect: "pending",
      build: "pending",
      deploy: "pending",
    });
    expect(stageStatuses("building", null)).toEqual({
      fetch: "unknown",
      detect: "unknown",
      build: "unknown",
      deploy: "pending",
    });
    expect(stageStatuses("building", "detect")).toEqual({
      fetch: "done",
      detect: "active",
      build: "pending",
      deploy: "pending",
    });
    expect(stageStatuses("deploying", null)).toEqual({
      fetch: "done",
      detect: "done",
      build: "done",
      deploy: "active",
    });
    expect(stageStatuses("deleting", null).fetch).toBe("unknown");
  });
});
