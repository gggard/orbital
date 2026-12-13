"use client";

import LaunchIcon from "@mui/icons-material/Launch";
import IconButton from "@mui/material/IconButton";
import Link from "@mui/material/Link";
import Tooltip from "@mui/material/Tooltip";
import Typography from "@mui/material/Typography";
import NextLink from "next/link";
import type { AdminAppOut } from "@/lib/types";

// What the overview's two card kinds (AppCard, AttentionCard) share.

/** The app page's Builds tab. */
export const buildsHref = (app: AdminAppOut) => `/apps/${app.id}?tab=builds`;
/** The app page's Logs tab (a failed rollout shows in the app's logs). */
export const logsHref = (app: AdminAppOut) => `/apps/${app.id}?tab=logs`;

/** Above everything else in a card: the slug's link covers the whole card
 * (a "stretched link"), so these must sit above it to stay usable. */
export const ABOVE = { position: "relative", zIndex: 1 } as const;

export function StretchedSlug({ app }: { readonly app: AdminAppOut }) {
  return (
    <Typography
      variant="h6"
      component="h3"
      noWrap
      sx={{ fontSize: "1.05rem", fontWeight: 700, minWidth: 0 }}
    >
      <Link
        component={NextLink}
        href={`/apps/${app.id}`}
        underline="hover"
        sx={{
          color: "text.primary",
          "&::after": { content: '""', position: "absolute", inset: 0 },
          "&:focus-visible": { outline: "none" },
        }}
      >
        {app.slug}
      </Link>
    </Typography>
  );
}

/** The open-app icon link, for an app that serves (its own state aside). */
export function OpenAppLink({ app }: { readonly app: AdminAppOut }) {
  return (
    <Tooltip title="Open app">
      <IconButton
        size="small"
        component="a"
        href={app.url}
        target="_blank"
        rel="noreferrer"
        aria-label={`Open ${app.slug} (new tab)`}
        sx={ABOVE}
      >
        <LaunchIcon fontSize="small" />
      </IconButton>
    </Tooltip>
  );
}

/** The card's frame: a stretched slug link, keyboard focus drawn on the card. */
export const cardFrameSx = {
  position: "relative",
  p: 2,
  display: "flex",
  flexDirection: "column",
  gap: 1.25,
  minWidth: 0,
  "&:focus-within:has(a:focus-visible)": {
    outline: "2px solid",
    outlineColor: "primary.main",
    outlineOffset: 2,
  },
} as const;
