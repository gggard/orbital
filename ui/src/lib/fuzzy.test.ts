import { describe, expect, it } from "vitest";
import { fuzzyMatch, fuzzyScore } from "./fuzzy";

const score = (q: string, t: string) => fuzzyMatch(q, t)?.score ?? null;

describe("fuzzyMatch", () => {
  it("matches everything with an empty or blank query", () => {
    expect(fuzzyMatch("", "anything")).toEqual({ score: 0, positions: [] });
    expect(fuzzyMatch("   ", "anything")).toEqual({ score: 0, positions: [] });
  });

  it("is case insensitive", () => {
    expect(fuzzyMatch("SALES", "sales-dashboard")).not.toBeNull();
    expect(fuzzyMatch("sales", "Sales-Dashboard")).not.toBeNull();
  });

  it("rejects text that lacks the characters in order", () => {
    expect(fuzzyMatch("xyz", "sales-dashboard")).toBeNull();
    expect(fuzzyMatch("ba", "ab")).toBeNull();
    expect(fuzzyMatch("toolong", "short")).toBeNull();
  });

  it("ranks exact over prefix over word-start substring over mid-word substring over scattered", () => {
    const exact = score("forecast", "forecast")!;
    const prefix = score("fore", "forecast")!;
    const wordStart = score("dash", "sales-dashboard")!;
    const midWord = score("cast", "forecast")!;
    const scattered = score("sd", "sales-dashboard")!;
    expect(exact).toBeGreaterThan(prefix);
    expect(prefix).toBeGreaterThan(wordStart);
    expect(wordStart).toBeGreaterThan(midWord);
    expect(midWord).toBeGreaterThan(scattered);
  });

  it("prefers the shorter text for the same prefix", () => {
    expect(score("chu", "churn")!).toBeGreaterThan(score("chu", "churn-model-v2")!);
  });

  it("picks word starts for scattered matches", () => {
    expect(fuzzyMatch("sd", "sales-dashboard")?.positions).toEqual([0, 6]);
    expect(fuzzyMatch("ia", "inventory-api")?.positions).toEqual([0, 10]);
  });

  it("falls back to plain greedy when skipping to a word start loses the match", () => {
    // the x at 5 is a word start, but there's no z after it
    expect(fuzzyMatch("xz", "axbz-x")?.positions).toEqual([1, 3]);
  });

  it("scores word-start scattered matches above mid-word ones", () => {
    expect(score("sd", "sales-dashboard")!).toBeGreaterThan(score("ld", "sales-dashboard")!);
  });

  it("never ranks a long scattered match above a contiguous one", () => {
    const q = "abcdefghijklmnopqrst";
    const spread = q.split("").join("-");
    expect(score(q, spread)!).toBeLessThan(score(q, `zz${q}`)!);
  });

  it("returns the substring's positions", () => {
    expect(fuzzyMatch("dash", "sales-dashboard")?.positions).toEqual([6, 7, 8, 9]);
    expect(fuzzyMatch("sal", "sales")?.positions).toEqual([0, 1, 2]);
  });
});

describe("fuzzyScore", () => {
  const fields = [
    { text: "churn-model", weight: 1 },
    { text: "ml", weight: 0.7 },
    { text: "data-science", weight: 0.6 },
  ];

  it("is 0 for an empty query", () => {
    expect(fuzzyScore("", fields)).toBe(0);
  });

  it("needs every word to match some field", () => {
    expect(fuzzyScore("churn ml", fields)).not.toBeNull();
    expect(fuzzyScore("churn xyz", fields)).toBeNull();
  });

  it("weights secondary fields lower", () => {
    const asName = fuzzyScore("ml", [{ text: "ml", weight: 1 }])!;
    const asTag = fuzzyScore("ml", [{ text: "ml", weight: 0.7 }])!;
    expect(asName).toBeGreaterThan(asTag);
  });

  it("accepts only contiguous matches in substring-only fields", () => {
    const tag = [{ text: "streamlit app", weight: 1, substringOnly: true }];
    expect(fuzzyScore("sa", tag)).toBeNull();
    expect(fuzzyScore("app", tag)).not.toBeNull();
    expect(fuzzyScore("stream", tag)).not.toBeNull();
  });

  it("takes each word's best field", () => {
    const best = fuzzyScore("data", fields)!;
    expect(best).toBeCloseTo(fuzzyMatch("data", "data-science")!.score * 0.6);
  });
});
