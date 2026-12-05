import { describe, expect, it } from "vitest";
import { fmtAgo, fmtCpu, fmtMem, fmtUtc } from "./format";

describe("fmtCpu", () => {
  it("formats sub-core values in millicores", () => {
    expect(fmtCpu(0.5)).toBe("500m");
    expect(fmtCpu(0.001)).toBe("1m");
  });

  it("formats values at or above one core with two decimals under 10", () => {
    expect(fmtCpu(1)).toBe("1.00");
    expect(fmtCpu(9.999)).toBe("10.00");
  });

  it("formats values at or above 10 cores with one decimal", () => {
    expect(fmtCpu(12.34)).toBe("12.3");
  });
});

describe("fmtMem", () => {
  it("formats sub-GiB values in MiB", () => {
    expect(fmtMem(1024 * 1024)).toBe("1 MiB");
    expect(fmtMem(512 * 1024 * 1024)).toBe("512 MiB");
  });

  it("formats GiB-and-above values in GiB with two decimals", () => {
    expect(fmtMem(2 * 1024 ** 3)).toBe("2.00 GiB");
    expect(fmtMem(1.5 * 1024 ** 3)).toBe("1.50 GiB");
  });
});

describe("fmtAgo", () => {
  // local times: days and dates follow the browser's calendar
  const now = new Date(2026, 11, 5, 12, 0, 0);
  const ago = (sec: number) => new Date(now.getTime() - sec * 1000);

  it("says 'just now' for anything under a minute, or in the future", () => {
    expect(fmtAgo(ago(30), now)).toBe("just now");
    expect(fmtAgo(ago(59), now)).toBe("just now");
    expect(fmtAgo(now.toISOString(), now)).toBe("just now");
    expect(fmtAgo(ago(-120), now)).toBe("just now");
  });

  it("formats minutes, rounded down", () => {
    expect(fmtAgo(ago(60), now)).toBe("1 min ago");
    expect(fmtAgo(ago(12 * 60 + 59), now)).toBe("12 min ago");
    expect(fmtAgo(ago(59 * 60 + 59), now)).toBe("59 min ago");
  });

  it("formats hours, rounded down", () => {
    expect(fmtAgo(ago(3600), now)).toBe("1 h ago");
    expect(fmtAgo(ago(3 * 3600 + 1800), now)).toBe("3 h ago");
    expect(fmtAgo(ago(24 * 3600 - 1), now)).toBe("23 h ago");
  });

  it("says 'yesterday' for the previous calendar day", () => {
    expect(fmtAgo(ago(24 * 3600), now)).toBe("yesterday");
    expect(fmtAgo(new Date(2026, 11, 4, 0, 5), now)).toBe("yesterday");
  });

  it("counts calendar days within the week", () => {
    expect(fmtAgo(new Date(2026, 11, 3, 23, 59), now)).toBe("2 days ago");
    expect(fmtAgo(new Date(2026, 10, 29, 12, 0), now)).toBe("6 days ago");
  });

  it("shows the date after a week, with the year only when it differs", () => {
    expect(fmtAgo(new Date(2026, 10, 28, 12, 0), now)).toBe("Nov 28");
    expect(fmtAgo(new Date(2026, 0, 2, 8, 0), now)).toBe("Jan 2");
    expect(fmtAgo(new Date(2025, 11, 2, 8, 0), now)).toBe("Dec 2, 2025");
  });

  it("defaults to the current time", () => {
    expect(fmtAgo(new Date(Date.now() - 5 * 60_000).toISOString())).toBe("5 min ago");
  });
});

describe("fmtUtc", () => {
  it("formats in UTC to the second, whatever the offset of the input", () => {
    expect(fmtUtc("2026-12-03T20:59:03.456Z")).toBe("2026-12-03 20:59:03 UTC");
    expect(fmtUtc("2026-12-03T21:59:03+01:00")).toBe("2026-12-03 20:59:03 UTC");
    expect(fmtUtc(new Date(Date.UTC(2026, 0, 2, 3, 4, 5)))).toBe("2026-01-02 03:04:05 UTC");
  });
});
