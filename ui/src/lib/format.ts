const MI = 2 ** 20;
const GI = 2 ** 30;

export function fmtCpu(cores: number): string {
  if (cores < 0.9995) return `${Math.round(cores * 1000)}m`;
  return `${cores.toFixed(cores < 10 ? 2 : 1)}`;
}

export function fmtMem(bytes: number): string {
  if (bytes < GI) return `${Math.round(bytes / MI)} MiB`;
  return `${(bytes / GI).toFixed(2)} GiB`;
}

const MINUTE = 60;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

function startOfDay(d: Date): number {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
}

/**
 * Relative time, short: "just now", "12 min ago", "3 h ago", "yesterday",
 * "4 days ago", then the date ("Dec 2", or "Dec 2, 2025" in another year).
 * Days and dates follow the browser's calendar (local time zone). The exact
 * time belongs in a tooltip: render times with the `<Time>` component
 * (components/Time.tsx), which does both. A time in the future (clock skew)
 * reads "just now".
 */
export function fmtAgo(value: string | Date, now: Date = new Date()): string {
  const then = new Date(value);
  const diffSec = Math.floor((now.getTime() - then.getTime()) / 1000);
  if (diffSec < MINUTE) return "just now";
  if (diffSec < HOUR) return `${Math.floor(diffSec / MINUTE)} min ago`;
  if (diffSec < DAY) return `${Math.floor(diffSec / HOUR)} h ago`;

  // calendar days, so yesterday at 9am is "yesterday" even 30 hours later;
  // rounded because a DST change makes a calendar day 23 or 25 hours long
  const days = Math.round((startOfDay(now) - startOfDay(then)) / (DAY * 1000));
  if (days <= 1) return "yesterday";
  if (days < 7) return `${days} days ago`;
  return then.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    ...(then.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }),
  });
}

/** Absolute time in UTC, to the second: "2026-12-03 20:59:03 UTC". */
export function fmtUtc(value: string | Date): string {
  return `${new Date(value).toISOString().slice(0, 19).replace("T", " ")} UTC`;
}
