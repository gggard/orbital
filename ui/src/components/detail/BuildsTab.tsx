"use client";

import HistoryIcon from "@mui/icons-material/History";
import Button from "@mui/material/Button";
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
import ConfirmDialog from "@/components/ConfirmDialog";
import LogPane from "@/components/LogPane";
import StateChip from "@/components/StateChip";
import { rollbackApp, useBuildLogs, useBuilds } from "@/lib/api";
import type { AppOut, BuildOut } from "@/lib/types";
import { mono } from "@/theme";

function duration(start: string, end: string | null): string {
  if (!end) return "—";
  const s = (new Date(end).getTime() - new Date(start).getTime()) / 1000;
  return s < 90 ? `${Math.round(s)}s` : `${Math.round(s / 60)}m ${Math.round(s % 60)}s`;
}

/** A build of another repository than the app's (issue #384): it can't be redeployed. */
export function otherRepository(app: AppOut, build: BuildOut): boolean {
  return build.repo_url !== null && build.repo_url !== app.repo_url;
}

/** Why the app can't be rolled back right now, or null if it can. */
export function rollbackBlocked(app: AppOut): string | null {
  if (app.state === "building") return "a build is in progress";
  if (app.state === "deleting") return "the app is being deleted";
  return null;
}

export default function BuildsTab({
  app,
  readOnly = false,
  onRolledBack,
}: {
  readonly app: AppOut;
  readonly readOnly?: boolean;
  /** after a rollback was scheduled (or refused), with a message for the user */
  readonly onRolledBack?: (message: string) => void;
}) {
  const { data: builds, mutate } = useBuilds(app.id);
  const [selected, setSelected] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<BuildOut | null>(null);
  const { data: buildLogs } = useBuildLogs(app.id, selected);

  const rows = [...(builds ?? [])].reverse();
  const blocked = rollbackBlocked(app);
  const columns = readOnly ? 5 : 6;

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
    <Stack spacing={2}>
      <TableContainer component={Paper} variant="outlined">
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>Build</TableCell>
              <TableCell>Commit</TableCell>
              <TableCell>Phase</TableCell>
              <TableCell>Started</TableCell>
              <TableCell>Duration</TableCell>
              {!readOnly && <TableCell align="right" aria-label="actions" />}
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.map((b) => {
              const current = b.id === app.current_build_id;
              return (
                <TableRow
                  key={b.id}
                  hover
                  selected={selected === b.id}
                  sx={{ cursor: "pointer" }}
                  onClick={() => setSelected(selected === b.id ? null : b.id)}
                >
                  <TableCell sx={{ fontFamily: mono, fontSize: "0.75rem" }}>
                    {b.id}
                    {current && (
                      <Chip size="small" label="current" color="primary" variant="outlined"
                        sx={{ ml: 1, fontFamily: "inherit" }} />
                    )}
                  </TableCell>
                  <TableCell sx={{ fontFamily: mono, fontSize: "0.75rem" }}>
                    {b.commit_sha?.slice(0, 10) ?? "—"}
                    {otherRepository(app, b) && (
                      <Tooltip title={`built from ${b.repo_url}: can't be redeployed`}>
                        <Chip size="small" label="other repository" variant="outlined"
                          sx={{ ml: 1, fontFamily: "inherit" }} />
                      </Tooltip>
                    )}
                  </TableCell>
                  <TableCell>
                    <StateChip state={b.phase} />
                  </TableCell>
                  <TableCell>{new Date(b.created_at).toLocaleString()}</TableCell>
                  <TableCell>{duration(b.created_at, b.finished_at)}</TableCell>
                  {!readOnly && (
                    <TableCell align="right" sx={{ py: 0 }}>
                      {b.redeployable && !current && (
                        <Tooltip describeChild title={blocked ?? "Run this build again, without rebuilding"}>
                          <span>
                            <Button
                              size="small"
                              startIcon={<HistoryIcon />}
                              disabled={!!blocked}
                              onClick={(e) => {
                                e.stopPropagation();
                                setConfirm(b);
                              }}
                            >
                              Redeploy this build
                            </Button>
                          </span>
                        </Tooltip>
                      )}
                    </TableCell>
                  )}
                </TableRow>
              );
            })}
            {rows.length === 0 && (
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
      <Collapse in={!!selected} unmountOnExit>
        <Typography variant="subtitle2" gutterBottom sx={{ fontFamily: mono }}>
          build {selected}
        </Typography>
        <LogPane text={buildLogs ?? "loading…"} maxHeight="50vh" />
      </Collapse>
      <ConfirmDialog
        open={!!confirm}
        title={`Redeploy build ${confirm?.id ?? ""}?`}
        text={
          `${app.slug} goes back to build ${confirm?.id ?? ""}` +
          (confirm?.commit_sha ? ` (commit ${confirm.commit_sha.slice(0, 10)})` : "") +
          ", without rebuilding. The app is then pinned to that commit: pushes and the " +
          `git poll won't redeploy it until you redeploy the head of ${app.branch}.`
        }
        confirmLabel="Redeploy"
        onClose={() => setConfirm(null)}
        onConfirm={() => confirm && rollback(confirm)}
      />
    </Stack>
  );
}
