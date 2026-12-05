"use client";

import Box from "@mui/material/Box";
import Card from "@mui/material/Card";
import Chip from "@mui/material/Chip";
import Stack from "@mui/material/Stack";
import Tooltip from "@mui/material/Tooltip";
import Typography from "@mui/material/Typography";
import { ABOVE, cardFrameSx, OpenAppLink, StretchedSlug } from "@/components/appCardParts";
import Sparkline from "@/components/Sparkline";
import StateDot, { categoryText } from "@/components/StateDot";
import Time from "@/components/Time";
import { shortSha } from "@/lib/appsOverview";
import { fmtCpu, fmtMem } from "@/lib/format";
import type { AdminAppOut, AppType } from "@/lib/types";
import { chartColors, mono } from "@/theme";

const TYPE_LABEL: Record<AppType, string> = {
  streamlit: "Streamlit",
  python: "Python",
  static: "Static",
};

function Metric({
  label,
  values,
  value,
  color,
}: {
  readonly label: string;
  readonly values: number[];
  readonly value: string;
  readonly color: string;
}) {
  return (
    <Stack direction="row" spacing={0.75} sx={{ alignItems: "center", minWidth: 0 }}>
      <Sparkline values={values} color={color} width={44} height={16} />
      <Typography variant="body2" color="text.secondary" noWrap>
        {label}{" "}
        <Box component="span" sx={{ fontFamily: mono, fontWeight: 600, color: "text.primary" }}>
          {value}
        </Box>
      </Typography>
    </Stack>
  );
}

/**
 * A compact app card (UI-SPEC §3.1): state dot, slug (links to the app),
 * type and private/pinned marks, open icon; `branch · sha · deployed
 * <Time>`; CPU and memory sparklines (`showMetrics`: admins, the only role
 * with bulk metrics); tags and owner groups. Actions live on the app's page
 * (and failed apps get an AttentionCard instead).
 */
export default function AppCard({
  app,
  showMetrics,
}: {
  readonly app: AdminAppOut;
  readonly showMetrics: boolean;
}) {
  const serves = app.state === "running" || app.state === "sleeping";
  const restarts = app.restarts ?? 0;

  return (
    <Card data-testid="app-card" sx={{ ...cardFrameSx, gap: 1 }}>
      <Stack direction="row" spacing={1} sx={{ alignItems: "center", minWidth: 0 }}>
        <StateDot state={app.state} />
        <StretchedSlug app={app} />
        <Typography variant="body2" color="text.secondary" noWrap sx={{ flexShrink: 0 }}>
          {TYPE_LABEL[app.app_type]}
          {!app.public && (
            <Tooltip
              title={
                app.allowed_groups.length
                  ? `restricted to: ${app.allowed_groups.join(", ")}`
                  : "any signed-in user"
              }
            >
              <Box component="span" sx={ABOVE}>
                {" · private"}
              </Box>
            </Tooltip>
          )}
          {app.pinned_commit && (
            <Tooltip title={`pinned to commit ${shortSha(app.pinned_commit)}`}>
              <Box component="span" sx={ABOVE}>
                {" · pinned"}
              </Box>
            </Tooltip>
          )}
        </Typography>
        <Box sx={{ flexGrow: 1 }} />
        {serves && <OpenAppLink app={app} />}
      </Stack>

      <Typography
        component="div"
        sx={{
          fontFamily: mono,
          fontSize: "0.8rem",
          color: "text.secondary",
          whiteSpace: "nowrap",
          overflow: "hidden",
          textOverflow: "ellipsis",
        }}
      >
        {app.branch}
        {app.current_commit && <> · {shortSha(app.current_commit)}</>}
        {app.deployed_at ? (
          <>
            {" · deployed "}
            <Box component="span" sx={ABOVE}>
              <Time value={app.deployed_at} />
            </Box>
          </>
        ) : (
          !app.current_commit && " · not deployed yet"
        )}
      </Typography>

      {showMetrics && (
        <Box sx={{ display: "grid", gridTemplateColumns: "1fr 1fr", columnGap: 1.5 }}>
          <Metric
            label="CPU"
            values={app.cpu_series}
            value={app.cpu !== null ? fmtCpu(app.cpu) : "—"}
            color={chartColors.cpu}
          />
          <Metric
            label="Mem"
            values={app.mem_series}
            value={app.mem !== null ? fmtMem(app.mem) : "—"}
            color={chartColors.mem}
          />
        </Box>
      )}

      <Stack direction="row" spacing={1} sx={{ alignItems: "center", minWidth: 0, mt: "auto" }}>
        <Stack direction="row" spacing={0.5} sx={{ minWidth: 0, overflow: "hidden", flexShrink: 1 }}>
          {app.tags.map((tag) => (
            <Chip key={tag} size="small" label={tag} sx={{ height: 22 }} />
          ))}
        </Stack>
        <Box sx={{ flexGrow: 1 }} />
        {restarts > 0 && (
          <Tooltip title={`${restarts} container restart${restarts === 1 ? "" : "s"}`}>
            <Typography
              variant="caption"
              sx={[{ ...ABOVE, fontWeight: 600, flexShrink: 0 }, categoryText("in_progress")]}
            >
              ⟳ {restarts} restart{restarts === 1 ? "" : "s"}
            </Typography>
          </Tooltip>
        )}
        <Typography variant="body2" color="text.secondary" noWrap sx={{ flexShrink: 0, maxWidth: "50%" }}>
          {app.owner_groups.join(", ")}
        </Typography>
      </Stack>
    </Card>
  );
}
