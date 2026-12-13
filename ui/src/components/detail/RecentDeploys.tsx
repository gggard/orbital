"use client";

import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import MuiLink from "@mui/material/Link";
import Skeleton from "@mui/material/Skeleton";
import Stack from "@mui/material/Stack";
import Tooltip from "@mui/material/Tooltip";
import Typography from "@mui/material/Typography";
import Link from "next/link";
import { useState } from "react";
import ConfirmDialog from "@/components/ConfirmDialog";
import Time from "@/components/Time";
import { rollbackBlocked } from "@/components/detail/BuildsTab";
import { rollbackApp, useBuilds } from "@/lib/api";
import type { AppOut, BuildOut } from "@/lib/types";
import { mono } from "@/theme";

/** How many builds the overview lists. */
export const RECENT_BUILDS = 4;

/** A build's trigger in words, for the row's secondary text. */
export function triggerLabel(trigger: BuildOut["trigger"]): string | null {
  switch (trigger) {
    case "create":
      return "created";
    case "manual":
      return "manual deploy";
    case "webhook":
      return "webhook";
    case "poll":
      return "git poll";
    case "settings":
      return "settings change";
    case "repo_change":
      return "repository change";
    default:
      return null;
  }
}

/** The colour of a build's phase dot. */
export function phaseColor(phase: BuildOut["phase"]): string {
  if (phase === "succeeded") return "success.main";
  if (phase === "failed") return "error.main";
  return "warning.main";
}

/** What the row's last column says or offers for this build. */
export type RowAction = "serving" | "failed" | "building" | "rollback" | null;

export function rowAction(app: AppOut, build: BuildOut, readOnly: boolean): RowAction {
  if (build.id === (app.deployed_build_id ?? app.current_build_id) && build.phase === "succeeded")
    return "serving";
  if (build.phase === "failed") return "failed";
  if (build.phase === "pending" || build.phase === "running") return "building";
  if (build.redeployable && !readOnly) return "rollback";
  return null;
}

/** The URL of a tab of this app's page (`tab` as in the page's `?tab=`). */
export const tabHref = (appId: string, tab: string) => `/apps/${appId}?tab=${tab}`;

function Row({
  app,
  build,
  readOnly,
  onRollback,
}: Readonly<{
  app: AppOut;
  build: BuildOut;
  readOnly: boolean;
  onRollback: (b: BuildOut) => void;
}>) {
  const action = rowAction(app, build, readOnly);
  const blocked = rollbackBlocked(app);
  const trigger = triggerLabel(build.trigger);
  const message = build.commit_message?.split("\n")[0].trim();
  return (
    <Box
      component="li"
      data-testid="recent-deploy"
      sx={{
        display: "grid",
        gridTemplateColumns: { xs: "10px auto 1fr auto", sm: "10px 5.5rem 1fr 7rem 7.5rem" },
        gridTemplateAreas: {
          xs: `"dot sha msg msg" ". time time action"`,
          sm: `"dot sha msg time action"`,
        },
        columnGap: 2,
        rowGap: 0.25,
        alignItems: "center",
        py: 1,
        minHeight: 44,
        borderTop: 1,
        borderColor: "divider",
      }}
    >
      <Box
        aria-hidden
        sx={{ gridArea: "dot", width: 10, height: 10, borderRadius: "50%", bgcolor: phaseColor(build.phase) }}
      />
      <Typography
        variant="body2"
        sx={{ gridArea: "sha", fontFamily: mono }}
        title={build.commit_sha ?? undefined}
      >
        {build.commit_sha?.slice(0, 7) ?? "—"}
      </Typography>
      <Typography variant="body2" noWrap sx={{ gridArea: "msg", minWidth: 0 }}>
        {message ? (
          <span title={build.commit_message ?? undefined}>{message}</span>
        ) : (
          <Box component="span" sx={{ color: "text.secondary" }}>
            build <span style={{ fontFamily: mono }}>{build.id}</span>
          </Box>
        )}
        {trigger && (
          <Box component="span" sx={{ color: "text.secondary" }}>
            {" "}
            · {trigger}
          </Box>
        )}
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ gridArea: "time" }}>
        <Time value={build.created_at} />
      </Typography>
      <Box sx={{ gridArea: "action", justifySelf: "end", textAlign: "right" }}>
        {action === "serving" && (
          <Typography variant="body2" sx={{ color: "success.main", fontWeight: 600 }}>
            serving
          </Typography>
        )}
        {action === "failed" && (
          <Typography variant="body2" sx={{ color: "error.main", fontWeight: 600 }}>
            build failed
          </Typography>
        )}
        {action === "building" && (
          <Typography variant="body2" sx={{ color: "warning.main", fontWeight: 600 }}>
            building…
          </Typography>
        )}
        {action === "rollback" && (
          <Tooltip describeChild title={blocked ?? "Run this build again, without rebuilding"}>
            <span>
              <Button
                size="small"
                disabled={!!blocked}
                onClick={() => onRollback(build)}
                aria-label={`Roll back to build ${build.id}`}
                sx={{ fontWeight: 600, minWidth: 0, mr: "-5px" }}
              >
                Roll back
              </Button>
            </span>
          </Tooltip>
        )}
      </Box>
    </Box>
  );
}

/** The list, or a skeleton while the builds load, or why it's empty. */
function RecentRows({
  app,
  builds,
  rows,
  readOnly,
  onRollback,
}: Readonly<{
  app: AppOut;
  builds: BuildOut[] | undefined;
  rows: BuildOut[];
  readOnly: boolean;
  onRollback: (build: BuildOut) => void;
}>) {
  if (!builds) return <Skeleton variant="rounded" height={120} />;
  if (rows.length === 0) {
    return (
      <Typography variant="body2" color="text.secondary">
        No builds yet: the first one starts in a few seconds.
      </Typography>
    );
  }
  return (
    <Box component="ul" aria-label="Recent deploys" sx={{ listStyle: "none", m: 0, p: 0 }}>
      {rows.map((b) => (
        <Row key={b.id} app={app} build={b} readOnly={readOnly} onRollback={onRollback} />
      ))}
    </Box>
  );
}

export default function RecentDeploys({
  app,
  readOnly = false,
  onRolledBack,
}: Readonly<{
  app: AppOut;
  readOnly?: boolean;
  /** after a rollback was scheduled (or refused), with a message for the user */
  onRolledBack?: (message: string) => void;
}>) {
  const { data: builds, mutate } = useBuilds(app.id, app.state);
  const [confirm, setConfirm] = useState<BuildOut | null>(null);
  const rows = [...(builds ?? [])].reverse().slice(0, RECENT_BUILDS);

  // the same call and confirmation as the Builds tab's
  const rollback = async (build: BuildOut) => {
    setConfirm(null);
    try {
      await rollbackApp(app.id, build.id);
      onRolledBack?.(`rolling back to build ${build.id}`);
    } catch (e) {
      onRolledBack?.(e instanceof Error ? e.message : String(e));
    }
    mutate();
  };

  return (
    <Card>
      <CardContent>
        <Stack direction="row" sx={{ alignItems: "baseline", justifyContent: "space-between", mb: 1 }}>
          <Typography variant="h6" component="h2">
            Recent deploys
          </Typography>
          {builds && builds.length > 0 && (
            <MuiLink component={Link} href={tabHref(app.id, "builds")} variant="body2" sx={{ fontWeight: 600 }}>
              All builds →
            </MuiLink>
          )}
        </Stack>
        <RecentRows app={app} builds={builds} rows={rows} readOnly={readOnly} onRollback={setConfirm} />
      </CardContent>
      <ConfirmDialog
        open={!!confirm}
        title={`Roll back to build ${confirm?.id ?? ""}?`}
        text={
          `${app.slug} goes back to build ${confirm?.id ?? ""}` +
          (confirm?.commit_sha ? ` (commit ${confirm.commit_sha.slice(0, 10)})` : "") +
          ", without rebuilding. The app is then pinned to that commit: pushes and the " +
          `git poll won't redeploy it until you redeploy the head of ${app.branch}.`
        }
        confirmLabel="Roll back"
        onClose={() => setConfirm(null)}
        onConfirm={() => confirm && rollback(confirm)}
      />
    </Card>
  );
}
