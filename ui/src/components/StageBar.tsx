"use client";

import Box from "@mui/material/Box";
import Typography from "@mui/material/Typography";
import { keyframes } from "@mui/material/styles";
import { STAGES, type Stage, type StageStatus } from "@/lib/appsOverview";

const LABEL: Record<Stage, string> = {
  fetch: "Fetch",
  detect: "Detect",
  build: "Build",
  deploy: "Deploy",
};

const STATUS_TEXT: Record<StageStatus, string> = {
  done: "done",
  active: "running",
  pending: "not started",
  unknown: "status unknown",
};

const pulse = keyframes`
  0%, 100% { opacity: 1; }
  50% { opacity: 0.45; }
`;

/**
 * A build's stages, fetch → detect → build → deploy, as a segmented bar: done
 * (green), running (amber, pulsing), not started (grey) or, while a build's
 * log doesn't say which stage runs, unknown (hatched). No durations: the API
 * has no stage times (UI-IMPROVEMENTS.md §3).
 */
export default function StageBar({ statuses }: { readonly statuses: Record<Stage, StageStatus> }) {
  return (
    <Box
      component="ol"
      aria-label="Build stages"
      sx={{
        listStyle: "none",
        m: 0,
        p: 0,
        display: "grid",
        gridTemplateColumns: "repeat(4, 1fr)",
        gap: 1,
      }}
    >
      {STAGES.map((stage) => {
        const status = statuses[stage];
        return (
          <Box component="li" key={stage} aria-label={`${LABEL[stage]}: ${STATUS_TEXT[status]}`}>
            <Box
              data-status={status}
              sx={{
                height: 4,
                borderRadius: 2,
                bgcolor:
                  status === "done"
                    ? "success.main"
                    : status === "active"
                      ? "warning.main"
                      : "action.disabledBackground",
                ...(status === "active" && {
                  animation: `${pulse} 1.6s ease-in-out infinite`,
                  "@media (prefers-reduced-motion: reduce)": { animation: "none" },
                }),
                ...(status === "unknown" && {
                  backgroundImage:
                    "repeating-linear-gradient(135deg, transparent 0 4px, var(--mui-palette-action-hover) 4px 8px)",
                }),
              }}
            />
            <Typography
              variant="caption"
              aria-hidden
              sx={{
                display: "block",
                mt: 0.5,
                fontWeight: status === "active" || status === "done" ? 600 : 400,
                color: status === "pending" || status === "unknown" ? "text.secondary" : "text.primary",
              }}
            >
              {LABEL[stage]}
            </Typography>
          </Box>
        );
      })}
    </Box>
  );
}
