"use client";

import CheckIcon from "@mui/icons-material/Check";
import ErrorOutlineIcon from "@mui/icons-material/ErrorOutlineOutlined";
import LockOutlinedIcon from "@mui/icons-material/LockOutlined";
import WarningAmberIcon from "@mui/icons-material/WarningAmber";
import CircularProgress from "@mui/material/CircularProgress";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import { Fragment, type ReactNode } from "react";
import { mono } from "@/theme";
import { foundFiles, inspectionProblem } from "./repo";
import type { Inspection } from "./useRepoInspection";

const code = { fontFamily: mono, fontSize: "0.82rem" } as const;

// `color` for the icon; the text too, unless `text` (warning orange is too
// light for small text on white)
function Line({
  icon,
  color,
  text,
  children,
}: Readonly<{ icon?: ReactNode; color: string; text?: string; children: ReactNode }>) {
  return (
    <Stack direction="row" spacing={0.75} sx={{ alignItems: "flex-start", color }}>
      {icon && <Stack sx={{ pt: "2px", "& svg": { fontSize: 16 } }}>{icon}</Stack>}
      <Typography
        variant="body2"
        sx={{ color: text ?? "inherit", minWidth: 0, overflowWrap: "anywhere" }}
      >
        {children}
      </Typography>
    </Stack>
  );
}

function joinFiles(files: string[]) {
  return files.map((f, i) => (
    <Fragment key={f}>
      {i > 0 && (i === files.length - 1 ? " and " : ", ")}
      <span style={code}>{f}</span>
    </Fragment>
  ));
}

/**
 * The repository check under the URL field (issue #406): a spinner while the
 * control plane inspects the repository, then what it found (reachable,
 * public or private, branch, files), or why it couldn't, in plain words.
 * Informative only: nothing here blocks the deploy.
 */
export default function RepoCheck({
  inspection,
  withCredential,
}: Readonly<{ inspection: Inspection; withCredential: boolean }>) {
  if (inspection.status === "idle") return null;
  if (inspection.status === "checking")
    return (
      <Line icon={<CircularProgress size={14} color="inherit" />} color="text.secondary">
        Checking the repository…
      </Line>
    );
  if (inspection.status === "unavailable")
    return inspection.detail ? <Line color="text.secondary">{inspection.detail}</Line> : null;

  const r = inspection.result;
  const warnings = (r.warnings ?? []).map((w) => (
    <Line key={w} icon={<WarningAmberIcon />} color="warning.main" text="text.primary">
      {w}
    </Line>
  ));
  if (!r.reachable || r.error_code) {
    const needs = r.error_code === "auth" || (r.needs_credential && !r.reachable);
    return (
      <Stack spacing={0.5}>
        <Line
          icon={needs ? <LockOutlinedIcon /> : <ErrorOutlineIcon />}
          color={needs ? "warning.main" : "error.main"}
          text={needs ? "text.primary" : undefined}
        >
          {inspectionProblem(r, withCredential)}
        </Line>
        {warnings}
      </Stack>
    );
  }
  const files = foundFiles(r);
  return (
    <Stack spacing={0.5} data-testid="repo-check">
      <Line icon={<CheckIcon />} color="success.main">
        Reachable · {r.needs_credential ? "private" : "public"}
        {r.branch && (
          <>
            {" "}
            · branch <b>{r.branch}</b>
          </>
        )}
        {files.length > 0 ? <> · found {joinFiles(files)}</> : null}
        {!r.detected_type && " · no app type detected: choose one below"}
      </Line>
      {warnings}
    </Stack>
  );
}
