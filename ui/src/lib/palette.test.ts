import { beforeEach, describe, expect, it, vi } from "vitest";
import { makeApp, makeMe } from "@/test-utils/fixtures";
import {
  appItem,
  MAX_RECENT,
  matchedPositions,
  pageItems,
  rankItems,
  readRecent,
  RECENT_KEY,
  rememberRecent,
} from "./palette";

const keys = (r: { items: { key: string }[] }) => r.items.map((i) => i.key);

describe("pageItems", () => {
  it("lists Admin for admins only", () => {
    expect(pageItems(makeMe({ role: "admin" })).map((p) => p.label)).toEqual([
      "Apps",
      "Credentials",
      "My tokens",
      "Admin",
    ]);
    for (const role of ["viewer", "creator"] as const)
      expect(pageItems(makeMe({ role })).map((p) => p.label)).toEqual([
        "Apps",
        "Credentials",
        "My tokens",
      ]);
  });
});

describe("rankItems", () => {
  const pages = pageItems(makeMe({ role: "viewer" }));
  const apps = [
    makeApp({ id: "a1", slug: "sales-dashboard", tags: ["finance"], owner_groups: ["data-science"] }),
    makeApp({ id: "a2", slug: "churn-model", tags: ["ml"], owner_groups: ["data-science"] }),
    makeApp({ id: "a3", slug: "handbook", tags: ["docs"], owner_groups: ["platform"], app_type: "static" }),
  ].map(appItem);

  it("lists pages then apps by slug for an empty query", () => {
    expect(keys(rankItems("", pages, apps, []))).toEqual([
      "page:/",
      "page:/credentials",
      "page:/tokens",
      "app:a2",
      "app:a3",
      "app:a1",
    ]);
  });

  it("puts recent picks first for an empty query, skipping unknown ones", () => {
    const r = rankItems("", pages, apps, ["app:a3", "app:gone", "page:/tokens"]);
    expect(keys(r).slice(0, 2)).toEqual(["app:a3", "page:/tokens"]);
    expect(r.recentCount).toBe(2);
    expect(keys(r)).toHaveLength(6); // no duplicates
  });

  it("matches slugs, tags, owners and page names", () => {
    expect(keys(rankItems("churn", pages, apps, []))).toEqual(["app:a2"]);
    expect(keys(rankItems("finance", pages, apps, []))).toEqual(["app:a1"]);
    expect(keys(rankItems("platform", pages, apps, []))).toEqual(["app:a3"]);
    expect(keys(rankItems("cred", pages, apps, []))[0]).toBe("page:/credentials");
    expect(keys(rankItems("api tokens", pages, apps, []))[0]).toBe("page:/tokens");
  });

  it("ranks a slug match above a tag match", () => {
    const more = [...apps, appItem(makeApp({ id: "a4", slug: "ml-lab", tags: [], owner_groups: [] }))];
    expect(keys(rankItems("ml", pages, more, [])).slice(0, 2)).toEqual(["app:a4", "app:a2"]);
  });

  it("doesn't match scattered letters in tags, owners or the type", () => {
    // "sa" is scattered in "Streamlit app" and "data-science", contiguous only in "sales-dashboard"
    expect(keys(rankItems("sa", [], apps, []))).toEqual(["app:a1"]);
    expect(keys(rankItems("static", [], apps, []))).toEqual(["app:a3"]);
  });

  it("combines words across fields", () => {
    expect(keys(rankItems("data churn", pages, apps, []))).toEqual(["app:a2"]);
  });

  it("returns nothing for a query that matches nothing", () => {
    expect(rankItems("zzz", pages, apps, [])).toEqual({ items: [], total: 0, recentCount: 0 });
  });

  it("lets a recent pick win a tie", () => {
    const twins = [
      appItem(makeApp({ id: "b1", slug: "report-a" })),
      appItem(makeApp({ id: "b2", slug: "report-b" })),
    ];
    expect(keys(rankItems("report", [], twins, []))).toEqual(["app:b1", "app:b2"]);
    expect(keys(rankItems("report", [], twins, ["app:b2"]))).toEqual(["app:b2", "app:b1"]);
  });

  it("caps the list and reports the full count", () => {
    const many = Array.from({ length: 300 }, (_, i) =>
      appItem(makeApp({ id: `m${i}`, slug: `app-${String(i).padStart(3, "0")}` })),
    );
    const r = rankItems("app", [], many, [], 50);
    expect(r.items).toHaveLength(50);
    expect(r.total).toBe(300);
    expect(rankItems("", pages, many, []).items).toHaveLength(50);
  });
});

describe("matchedPositions", () => {
  it("highlights the label's matched characters", () => {
    const item = appItem(makeApp({ slug: "sales-dashboard" }));
    expect([...matchedPositions("sd", item)].sort((a, b) => a - b)).toEqual([0, 6]);
    expect(matchedPositions("", item).size).toBe(0);
    expect(matchedPositions("zz", item).size).toBe(0);
  });
});

describe("recent picks", () => {
  beforeEach(() => localStorage.clear());

  it("starts empty", () => {
    expect(readRecent()).toEqual([]);
  });

  it("keeps the newest first, without duplicates, at most MAX_RECENT", () => {
    for (let i = 0; i < MAX_RECENT + 2; i++) rememberRecent(`app:${i}`);
    rememberRecent("app:3");
    const r = readRecent();
    expect(r[0]).toBe("app:3");
    expect(r).toHaveLength(MAX_RECENT);
    expect(new Set(r).size).toBe(r.length);
  });

  it.each([
    ["not json", "{oops"],
    ["an object", '{"a": 1}'],
    ["a number", "42"],
    ["null", "null"],
  ])("tolerates %s in storage", (_, raw) => {
    localStorage.setItem(RECENT_KEY, raw);
    expect(readRecent()).toEqual([]);
    rememberRecent("page:/");
    expect(readRecent()).toEqual(["page:/"]);
  });

  it("drops entries that aren't item keys", () => {
    localStorage.setItem(
      RECENT_KEY,
      JSON.stringify(["app:x", 7, null, "bogus", "page:/tokens", "app:x", `app:${"y".repeat(300)}`]),
    );
    expect(readRecent()).toEqual(["app:x", "page:/tokens"]);
  });

  it("works when storage throws", () => {
    const get = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("denied");
    });
    const set = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("quota");
    });
    expect(readRecent()).toEqual([]);
    expect(() => rememberRecent("page:/")).not.toThrow();
    get.mockRestore();
    set.mockRestore();
  });
});
