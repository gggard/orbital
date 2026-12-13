"use client";

import HistoryIcon from "@mui/icons-material/History";
import ReplayIcon from "@mui/icons-material/Replay";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import ButtonBase from "@mui/material/ButtonBase";
import Chip from "@mui/material/Chip";
import Collapse from "@mui/material/Collapse";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableContainer from "@mui/material/TableContainer";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import Tooltip from "@mui/material/Tooltip";
import Typography from "@mui/material/Typography";
import Paper from "@mui/material/Paper";
import { useState } from "react";
import BuildLog, { type DeployStage } from "@/components/BuildLog";
import ConfirmDialog from "@/components/ConfirmDialog";
import StateChip from "@/components/StateChip";
import Time from "@/components/Time";
import { deployApp, rollbackApp, useBuildLogs, useBuilds } from "@/lib/api";
import { fmtDuration } from "@/lib/buildlog";
import type { AppOut, BuildOut } from "@/lib/types";
import { linkColor, mono } from "@/theme";

/** How long a finished build took, or "—" while it runs. */
export function duration(start: string, end: string | null): string {
  if (!end) return "—";
  const ms = new Date(end).getTime() - new Date(start).getTime();
  return Number.isFinite(ms) && ms >= 0 ? fmtDuration(Math.max(ms, 1000)) : "—";
}

/** A build of another repository than the app's (issue #384): it can't be redeployed. */
export function otherRepository(app: AppOut, build: BuildOut): boolean {
  return build.repo_url !== null && build.repo_url !== app.repo_url;
}

/** Why the app can't be rolled back (or a build retried) right now, or null if it can. */
export function rollbackBlocked(app: AppOut): string | null {
  if (app.state === "building") return "a build is in progress";
  if (app.state === "deleting") return "the app is being deleted";
  return null;
}

/** What started a build, in words. */
export function triggerText(build: BuildOut): string {
  switch (build.trigger) {
    case "create":
      return "created";
    case "manual":
      return build.requested_by ?? "manual deploy";
    case "webhook":
      return "push webhook";
    case "poll":
      return "git poll";
    case "settings":
      return "settings change";
    case "repo_change":
      return "repository change";
    default:
      return "—";
  }
}

/** The build the app serves: `deployed_build_id`, or for apps deployed before
 * it was recorded, the current build when it succeeded and the app runs. */
export function servingBuildId(app: AppOut, builds: readonly BuildOut[]): string | null {
  if (app.deployed_build_id) return app.deployed_build_id;
  const current = builds.find((b) => b.id === app.current_build_id);
  return current?.phase === "succeeded" && ["running", "sleeping"].includes(app.state)
    ? current.id
    : null;
}

/** The log's last row: what became of the image. */
export function deployStage(app: AppOut, build: BuildOut, servingId: string | null): DeployStage {
  const latest = build.id === app.current_build_id;
  if (build.phase === "failed") {
    if (latest && servingId && servingId !== build.id) {
      return { status: "skipped", summary: "skipped · the previous build keeps serving" };
    }
    return { status: "skipped", summary: latest ? "skipped · nothing is deployed" : "skipped" };
  }
  if (build.phase !== "succeeded") return { status: "pending", summary: "waiting for the image" };
  if (build.id === servingId) {
    if (app.state === "deploying") return { status: "running", summary: "rolling out" };
    if (app.state === "deploy_failed") return { status: "failed", summary: "the rollout failed" };
    return { status: "done", summary: "serving now" };
  }
  if (latest && app.state === "deploy_failed") {
    return { status: "failed", summary: "the rollout failed" };
  }
  return { status: "done", summary: "deployed · no longer serving" };
}

const short = (sha: string | null | undefined) => sha?.slice(0, 7) ?? null;

export default function BuildsTab({
  app,
  readOnly = false,
  onRolledBack,
}: {
  readonly app: AppOut;
  readonly readOnly?: boolean;
  /** after a rollback or retry was scheduled (or refused), with a message for the user */
  readonly onRolledBack?: (message: string) => void;
}) {
  const { data: builds, mutate } = useBuilds(app.id, app.state);
  // undefined: not chosen yet (the latest build opens when it failed or runs)
  const [selected, setSelected] = useState<string | null | undefined>(undefined);
  const [confirm, setConfirm] = useState<BuildOut | null>(null);
  const [retrying, setRetrying] = useState(false);

  const rows = [...(builds ?? [])].reverse();
  if (selected === undefined && builds) {
    const latest = rows[0];
    // a cached list (the Overview's) can still say "running" for a build that
    // has finished: open a running build only while the app builds, and
    // otherwise wait for the list to catch up
    const stale = latest?.phase === "running" && app.state !== "building";
    if (!stale) setSelected(latest && latest.phase !== "succeeded" ? latest.id : null);
  }
  const open = selected ?? null;
  const { data: buildLogs, error: logError } = useBuildLogs(app.id, open);
  const openBuild = rows.find((b) => b.id === open) ?? null;

  const blocked = rollbackBlocked(app);
  const servingId = servingBuildId(app, rows);
  const retryable = rows[0]?.phase === "failed" ? rows[0].id : null;
  const columns = readOnly ? 5 : 6;

  const toggle = (id: string) => setSelected(open === id ? null : id);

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

  const retry = async () => {
    setRetrying(true);
    try {
      // a pinned app builds its pinned commit (and stays pinned)
      await deployApp(app.id, app.pinned_commit ?? undefined);
      onRolledBack?.("retry scheduled");
    } catch (e) {
      onRolledBack?.(e instanceof Error ? e.message : String(e));
    } finally {
      setRetrying(false);
    }
    mutate();
  };

  const rollbackTarget = short(confirm?.commit_sha) ?? `build ${confirm?.id ?? ""}`;
  return (
    <Stack spacing={3}>
      <TableContainer component={Paper} variant="outlined">
        <Table size="small" sx={{ minWidth: 720 }}>
          <TableHead>
            <TableRow>
              <TableCell>Commit</TableCell>
              <TableCell>Triggered by</TableCell>
              <TableCell>Result</TableCell>
              <TableCell>When</TableCell>
              <TableCell>Duration</TableCell>
              {!readOnly && <TableCell align="right">Actions</TableCell>}
            </TableRow>
          </TableHead>
          <TableBody>
            {builds === undefined && (
              <TableRow>
                <TableCell colSpan={columns}>
                  <Typography variant="body2" color="text.secondary">
                    loading builds…
                  </Typography>
                </TableCell>
              </TableRow>
            )}
            {rows.map((b) => {
              const serving = b.id === servingId;
              const isOpen = open === b.id;
              const canRollBack = b.redeployable && !serving && b.id !== app.current_build_id;
              const commitNote = b.commit_sha ? ` (commit ${short(b.commit_sha)})` : "";
              return (
                <TableRow
                  key={b.id}
                  data-build-id={b.id}
                  hover
                  selected={isOpen}
                  onClick={() => toggle(b.id)}
                  sx={{
                    cursor: "pointer",
                    "&.Mui-selected, &.Mui-selected:hover": {
                      bgcolor: "action.hover",
                      boxShadow: `inset 3px 0 0 ${linkColor}`,
                    },
                    "& > td": { py: 1.25 },
                  }}
                >
                  <TableCell sx={{ maxWidth: 420 }}>
                    <Stack direction="row" spacing={1} sx={{ alignItems: "center", minWidth: 0 }}>
                      <ButtonBase
                        aria-expanded={isOpen}
                        aria-label={`Log of build ${b.id}${commitNote}`}
                        onClick={(e) => {
                          e.stopPropagation();
                          toggle(b.id);
                        }}
                        sx={{
                          gap: 1.25,
                          minWidth: 0,
                          justifyContent: "flex-start",
                          borderRadius: 1,
                          font: "inherit",
                          textAlign: "left",
                          "&.Mui-focusVisible": { outline: "2px solid", outlineColor: linkColor, outlineOffset: 2 },
                        }}
                      >
                        <Box component="span" sx={{ fontFamily: mono, fontSize: "0.8rem", flexShrink: 0 }}>
                          {short(b.commit_sha) ?? b.id}
                        </Box>
                        <Box
                          component="span"
                          title={b.commit_message ?? undefined}
                          sx={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", minWidth: 0 }}
                        >
                          {b.commit_message ?? (
                            <Box component="span" sx={{ color: "text.secondary" }}>
                              {b.phase === "running" || b.phase === "pending" ? "building…" : ""}
                            </Box>
                          )}
                        </Box>
                      </ButtonBase>
                      {otherRepository(app, b) && (
                        <Tooltip title={`built from ${b.repo_url}: can't be redeployed`}>
                          <Chip size="small" label="other repository" variant="outlined"
                            sx={{ fontFamily: mono, fontSize: "0.7rem", flexShrink: 0 }} />
                        </Tooltip>
                      )}
                    </Stack>
                  </TableCell>
                  <TableCell sx={{ whiteSpace: "nowrap", maxWidth: 220, overflow: "hidden", textOverflow: "ellipsis" }}>
                    {b.requested_by && b.trigger !== "manual" ? (
                      <Tooltip title={`by ${b.requested_by}`} describeChild>
                        <span>{triggerText(b)}</span>
                      </Tooltip>
                    ) : (
                      triggerText(b)
                    )}
                  </TableCell>
                  <TableCell>
                    {serving ? (
                      <Chip size="small" color="success" label="Serving" data-testid="serving"
                        sx={{ fontWeight: 600 }} />
                    ) : (
                      <StateChip state={b.phase} />
                    )}
                  </TableCell>
                  <TableCell sx={{ whiteSpace: "nowrap" }}>
                    <Time value={b.created_at} />
                  </TableCell>
                  <TableCell sx={{ whiteSpace: "nowrap", fontVariantNumeric: "tabular-nums" }}>
                    {duration(b.created_at, b.finished_at)}
                  </TableCell>
                  {!readOnly && (
                    <TableCell align="right" sx={{ py: 0, whiteSpace: "nowrap" }}>
                      {canRollBack && (
                        <Tooltip describeChild title={blocked ?? "Deploy this build's image again, without rebuilding"}>
                          <span>
                            <Button
                              size="small"
                              variant="outlined"
                              startIcon={<HistoryIcon />}
                              disabled={!!blocked}
                              onClick={(e) => {
                                e.stopPropagation();
                                setConfirm(b);
                              }}
                            >
                              Roll back to this
                            </Button>
                          </span>
                        </Tooltip>
                      )}
                      {b.id === retryable && (
                        <Tooltip
                          describeChild
                          title={
                            blocked ??
                            (app.pinned_commit
                              ? `Build commit ${short(app.pinned_commit)} again`
                              : `Build the head of ${app.branch} again`)
                          }
                        >
                          <span>
                            <Button
                              size="small"
                              variant="outlined"
                              startIcon={<ReplayIcon />}
                              disabled={!!blocked || retrying}
                              onClick={(e) => {
                                e.stopPropagation();
                                void retry();
                              }}
                            >
                              Retry
                            </Button>
                          </span>
                        </Tooltip>
                      )}
                    </TableCell>
                  )}
                </TableRow>
              );
            })}
            {builds !== undefined && rows.length === 0 && (
              <TableRow>
                <TableCell colSpan={columns}>
                  <Typography variant="body2" color="text.secondary">
                    no builds yet
                  </Typography>
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </TableContainer>
      <Collapse in={!!openBuild} unmountOnExit>
        {openBuild && (
          <BuildLog
            key={openBuild.id}
            text={buildLogs}
            error={logError}
            phase={openBuild.phase}
            fileName={`${app.slug}-build-${openBuild.id}.log`}
            deploy={deployStage(app, openBuild, servingId)}
            title={
              <Typography component="h2" variant="subtitle1" sx={{ fontWeight: 650 }} noWrap>
                Build{" "}
                <Box component="span" sx={{ fontFamily: mono }}>
                  {short(openBuild.commit_sha) ?? openBuild.id}
                </Box>{" "}
                log
                {openBuild.commit_sha && (
                  <Typography component="span" variant="caption" color="text.secondary"
                    sx={{ ml: 1, fontFamily: mono }}>
                    {openBuild.id}
                  </Typography>
                )}
              </Typography>
            }
          />
        )}
      </Collapse>
      <ConfirmDialog
        open={!!confirm}
        title={`Roll back to ${rollbackTarget}?`}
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
    </Stack>
  );
}
