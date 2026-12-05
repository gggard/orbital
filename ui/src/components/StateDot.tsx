"use client";

import Box from "@mui/material/Box";
import type { Theme } from "@mui/material/styles";
import type { SystemStyleObject } from "@mui/system";
import { CATEGORY_OF, STATE_LABEL, type Category } from "@/lib/appsOverview";
import type { AppState } from "@/lib/types";

/** A state category's dot colour. */
export const CATEGORY_DOT: Record<Category, string> = {
  failed: "error.main",
  in_progress: "warning.main",
  running: "success.main",
  sleeping: "text.disabled",
};

/**
 * Text in a state category's colour, readable (WCAG AA) in both colour
 * schemes: warning.main is too light for text on a light background, and
 * error.main too dark on the dark one.
 */
export function categoryText(category: Category): (theme: Theme) => SystemStyleObject<Theme> {
  return (theme) => {
    const p = theme.vars?.palette ?? theme.palette;
    const color = {
      failed: [p.error.dark, p.error.light],
      in_progress: [p.warning.dark, p.warning.light],
      running: [p.success.dark, p.success.light],
      sleeping: [p.text.secondary, p.text.secondary],
    }[category];
    return { color: color[0], ...theme.applyStyles("dark", { color: color[1] }) };
  };
}

/** A small coloured dot for an app's state, labelled for screen readers. */
export default function StateDot({
  state,
  size = 8,
}: {
  readonly state: AppState;
  readonly size?: number;
}) {
  return (
    <Box
      role="img"
      aria-label={`state: ${STATE_LABEL[state]}`}
      title={STATE_LABEL[state]}
      sx={{
        width: size,
        height: size,
        borderRadius: "50%",
        bgcolor: CATEGORY_DOT[CATEGORY_OF[state]],
        flexShrink: 0,
        display: "inline-block",
      }}
    />
  );
}
