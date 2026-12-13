"use client";

import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import Stack from "@mui/material/Stack";
import Tooltip from "@mui/material/Tooltip";
import Typography from "@mui/material/Typography";
import NextLink from "next/link";
import { useState } from "react";
import AppTypeIcon from "@/components/AppTypeIcon";
import {
  ABOVE,
  buildsHref,
  cardFrameSx,
  logsHref,
  OpenAppLink,
  StretchedSlug,
} from "@/components/appCardParts";
import StageBar from "@/components/StageBar";
import StateChip from "@/components/StateChip";
import { deployApp, useBuildLogs } from "@/lib/api";
import {
  CATEGORY_OF,
  shortSha,
  stageFromLog,
  stageStatuses,
} from "@/lib/appsOverview";
import type { AdminAppOut } from "@/lib/types";
import { mono } from "@/theme";


/**
 * A "Needs attention" card (UI-SPEC §3.1). Failed: the error in a code box,
 * View build log, Redeploy (not for viewers) and what still serves. In
 * progress: the stage bar and a link to the build log. `followLog` lets a
 * building app's card read its build log for the stage markers (one request
 * per building card: the overview turns it off past a few of them).
 */
export default function AttentionCard({
  app,
  readOnly,
  followLog,
  onAction,
}: {
  readonly app: AdminAppOut;
  readonly readOnly: boolean;
  readonly followLog: boolean;
  readonly onAction: (msg: string) => void;
}) {
  const failed = CATEGORY_OF[app.state] === "failed";
  const building = app.state === "building";
  const { data: log } = useBuildLogs(
    app.id,
    building && followLog ? app.current_build_id : null,
  );
  const [busy, setBusy] = useState(false);

  const redeploy = async () => {
    setBusy(true);
    try {
      // a pinned app rebuilds its pinned commit: a retry doesn't unpin it
      await deployApp(app.id, app.pinned_commit ?? undefined);
      onAction(`redeploying ${app.slug}`);
    } catch (e) {
      onAction(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  // what serves while this build failed or runs: the earlier deploy
  // (deploy_failed: current_commit is the build whose rollout failed)
  const serving =
    app.current_commit && app.state !== "deploy_failed" && app.state !== "deleting"
      ? shortSha(app.current_commit)
      : null;

  return (
    <Card
      data-testid="attention-card"
      sx={{
        ...cardFrameSx,
        ...(failed && { borderColor: "error.main" }),
      }}
    >
      <Stack direction="row" spacing={1} sx={{ alignItems: "center", minWidth: 0 }}>
        <Box sx={{ ...ABOVE, display: "flex" }}>
          <AppTypeIcon appType={app.app_type} fontSize={18} />
        </Box>
        <StretchedSlug app={app} />
        <Box sx={{ flexGrow: 1 }} />
        {serving && <OpenAppLink app={app} />}
        <StateChip state={app.state} />
      </Stack>

      <Typography
        sx={{
          fontFamily: mono,
          fontSize: "0.8rem",
          color: "text.secondary",
          whiteSpace: "nowrap",
          overflow: "hidden",
          textOverflow: "ellipsis",
        }}
      >
        {app.repo_url.replace(/^https?:\/\//, "")} @ {app.branch}
      </Typography>

      {failed && (
        <Tooltip title={app.error ?? ""} placement="bottom-start">
          <Box
            component="pre"
            data-testid="app-error"
            sx={{
              ...ABOVE,
              m: 0,
              px: 1.5,
              py: 1,
              borderRadius: 1,
              border: 1,
              borderColor: "error.main",
              bgcolor: "rgba(var(--mui-palette-error-mainChannel) / 0.06)",
              color: "error.main",
              fontFamily: mono,
              fontSize: "0.8rem",
              whiteSpace: "pre-wrap",
              wordBreak: "break-word",
              display: "-webkit-box",
              WebkitLineClamp: 3,
              WebkitBoxOrient: "vertical",
              overflow: "hidden",
            }}
          >
            {app.error || `${app.state.replace("_", " ")}, no message`}
          </Box>
        </Tooltip>
      )}

      {!failed && app.state !== "deleting" && (
        <StageBar statuses={stageStatuses(app.state, stageFromLog(log))} />
      )}

      <Stack
        direction="row"
        spacing={1}
        useFlexGap
        sx={{ alignItems: "center", flexWrap: "wrap", mt: "auto" }}
      >
        {app.state === "deploy_failed" ? (
          <Button variant="outlined" size="small" component={NextLink} href={logsHref(app)} sx={ABOVE}>
            View logs
          </Button>
        ) : (
          app.state !== "deleting" && (
            <Button
              variant="outlined"
              size="small"
              component={NextLink}
              href={buildsHref(app)}
              sx={ABOVE}
            >
              {failed ? "View build log" : "Follow build log"}
            </Button>
          )
        )}
        {failed && !readOnly && (
          <Tooltip
            title={
              app.pinned_commit
                ? `Rebuild the pinned commit ${shortSha(app.pinned_commit)}`
                : `Rebuild the head of ${app.branch}`
            }
          >
            <span style={{ position: "relative", zIndex: 1 }}>
              <Button variant="outlined" size="small" disabled={busy} onClick={redeploy}>
                Redeploy
              </Button>
            </span>
          </Tooltip>
        )}
        <Box sx={{ flexGrow: 1 }} />
        {serving && (
          <Typography variant="body2" color="text.secondary" sx={{ whiteSpace: "nowrap" }}>
            still serving{" "}
            <Box component="span" sx={{ fontFamily: mono }}>
              {serving}
            </Box>
          </Typography>
        )}
      </Stack>
    </Card>
  );
}
