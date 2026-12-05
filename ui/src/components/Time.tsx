"use client";

import Box from "@mui/material/Box";
import Tooltip from "@mui/material/Tooltip";
import type { SxProps, Theme } from "@mui/material/styles";
import type { ReactNode } from "react";
import { useEffect, useState } from "react";
import { fmtAgo, fmtUtc } from "@/lib/format";

/**
 * A point in time, the one way the console shows one.
 *
 *   <Time value={build.created_at} />                  "2 h ago", tooltip "2026-12-03 20:59:03 UTC"
 *   <Time value={build.created_at} variant="absolute" /> "2026-12-03 20:59:03 UTC", tooltip "2 h ago"
 *   <Time value={app.last_seen_at} fallback="never" />  for a nullable field
 *
 * Renders a `<time dateTime="…">` (machine-readable, ISO 8601) inside the
 * surrounding typography, so wrap it in a `Typography` for size and colour.
 * The tooltip is a description of the element (`aria-describedby` while open,
 * a `title` otherwise), and the relative text refreshes once a minute.
 * Relative text comes from `fmtAgo` (lib/format.ts): "just now", "12 min
 * ago", "3 h ago", "yesterday", "4 days ago", then "Dec 2".
 */
export interface TimeProps {
  /** ISO 8601 string as the API sends it, or a Date. */
  readonly value: string | Date | null | undefined;
  /** `relative` (default): relative text, UTC in the tooltip. `absolute`: the reverse. */
  readonly variant?: "relative" | "absolute";
  /** Shown when `value` is missing or not a valid time. Default "—". */
  readonly fallback?: ReactNode;
  readonly sx?: SxProps<Theme>;
}

const listeners = new Set<() => void>();
let timer: ReturnType<typeof setInterval> | undefined;

// one shared timer for every <Time> on the page, running while any is mounted
function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  timer ??= setInterval(() => listeners.forEach((l) => l()), 60_000);
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0 && timer !== undefined) {
      clearInterval(timer);
      timer = undefined;
    }
  };
}

/** The current time, updated once a minute (shared timer). */
export function useNow(): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => subscribe(() => setNow(new Date())), []);
  return now;
}

export default function Time({ value, variant = "relative", fallback = "—", sx }: TimeProps) {
  const now = useNow();
  const date = value == null ? null : new Date(value);
  if (!date || Number.isNaN(date.getTime())) return <>{fallback}</>;

  const relative = fmtAgo(date, now);
  const absolute = fmtUtc(date);
  const [text, tooltip] = variant === "absolute" ? [absolute, relative] : [relative, absolute];
  return (
    <Tooltip title={tooltip} describeChild>
      <Box component="time" dateTime={date.toISOString()} sx={sx}>
        {text}
      </Box>
    </Tooltip>
  );
}
