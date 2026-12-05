"use client";

import PushPinOutlinedIcon from "@mui/icons-material/PushPinOutlined";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Link from "@mui/material/Link";
import MenuItem from "@mui/material/MenuItem";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import NextLink from "next/link";
import RepositoryAccess from "@/components/RepositoryAccess";
import { mono } from "@/theme";
import { PYTHON_VERSIONS, accessRepoUrl, applies, fieldChanged, repoChanged } from "./form";
import { type SectionProps, readOnlyInput } from "./sectionProps";
import SettingsSection, { SubBlock } from "./SettingsSection";

const monoInput = { sx: { fontFamily: mono, fontSize: "0.85rem" } };

export default function SourceSection(props: Readonly<SectionProps>) {
  const { app, values: v, set, errors, readOnly } = props;
  const ro = readOnlyInput(readOnly);
  const moved = repoChanged(app, v) && !errors.repoUrl;
  const pythonVersions = [...new Set([...PYTHON_VERSIONS, app.python_version ?? PYTHON_VERSIONS[0]])];

  return (
    <SettingsSection
      id="source"
      description={
        <>
          Where builds fetch from. Changing the repository, the branch or what&apos;s built rebuilds
          the app.
        </>
      }
    >
      <Stack spacing={2}>
        <TextField
          label="Repository"
          size="small"
          fullWidth
          value={v.repoUrl}
          onChange={(e) => set("repoUrl", e.target.value)}
          error={!!errors.repoUrl}
          helperText={
            errors.repoUrl ?? (readOnly ? undefined : "changing it rebuilds the app from the new repository")
          }
          slotProps={{ input: { ...monoInput, ...ro } }}
        />
        {moved && (
          <Alert severity="info" variant="outlined">
            The app will be rebuilt from the branch head of the new repository (a pinned app is
            unpinned), and its earlier builds can no longer be redeployed. Repository access, below,
            is checked against the new URL when you save. The webhook URL stays the same: remove it
            from the old repository.
          </Alert>
        )}
        <Box
          sx={{
            display: "grid",
            gap: 2,
            gridTemplateColumns: { xs: "1fr", sm: "repeat(auto-fit, minmax(160px, 1fr))" },
          }}
        >
          <TextField
            label="Branch"
            size="small"
            value={v.branch}
            onChange={(e) => set("branch", e.target.value)}
            error={!!errors.branch}
            helperText={errors.branch}
            slotProps={{ input: ro }}
          />
          {applies(app, "mainFile") && (
            <TextField
              label="Main file"
              size="small"
              value={v.mainFile}
              onChange={(e) => set("mainFile", e.target.value)}
              error={!!errors.mainFile}
              helperText={errors.mainFile}
              slotProps={{ input: ro }}
            />
          )}
          {applies(app, "buildCommand") && (
            <TextField
              label="Build command (optional)"
              size="small"
              placeholder="npm run build"
              value={v.buildCommand}
              onChange={(e) => set("buildCommand", e.target.value)}
              error={!!errors.buildCommand}
              helperText={errors.buildCommand}
              slotProps={{ input: ro }}
            />
          )}
          {applies(app, "outputDir") && (
            <TextField
              label="Output directory"
              size="small"
              value={v.outputDir}
              onChange={(e) => set("outputDir", e.target.value)}
              error={!!errors.outputDir}
              helperText={errors.outputDir}
              slotProps={{ input: ro }}
            />
          )}
          {applies(app, "python") && (
            <TextField
              label="Python"
              size="small"
              select
              value={v.python}
              onChange={(e) => set("python", e.target.value)}
              error={!!errors.python}
              helperText={errors.python}
              slotProps={{ input: ro }}
            >
              {pythonVersions.map((p) => (
                <MenuItem key={p} value={p}>
                  {p}
                </MenuItem>
              ))}
            </TextField>
          )}
        </Box>
        {applies(app, "startCommand") && (
          <TextField
            label="Start command"
            size="small"
            fullWidth
            value={v.startCommand}
            onChange={(e) => set("startCommand", e.target.value)}
            error={!!errors.startCommand}
            helperText={
              errors.startCommand ?? "run from the repository root, without a shell; serve HTTP on $PORT"
            }
            slotProps={{ input: { ...monoInput, ...ro } }}
          />
        )}
        {applies(app, "healthPath") && (
          <TextField
            label="Health check path"
            size="small"
            fullWidth
            value={v.healthPath}
            onChange={(e) => set("healthPath", e.target.value)}
            error={!!errors.healthPath}
            helperText={errors.healthPath ?? "changing it restarts the app, without a rebuild"}
            slotProps={{ input: ro }}
          />
        )}
        {app.pinned_commit && (
          <Stack direction="row" spacing={1} sx={{ alignItems: "flex-start", color: "text.secondary" }}>
            <PushPinOutlinedIcon fontSize="small" sx={{ mt: 0.25 }} />
            <Typography variant="body2">
              Pinned to commit{" "}
              <Box component="span" sx={{ fontFamily: mono }}>
                {app.pinned_commit.slice(0, 10)}
              </Box>
              : another branch or repository unpins the app and builds its head; the other changes
              rebuild the pinned commit.
            </Typography>
          </Stack>
        )}
        <SubBlock id="repository-access">
          {readOnly ? (
            <TextField
              label="Repository access"
              size="small"
              fullWidth
              value={app.git_credential_name ?? "None — public repository"}
              slotProps={{ input: ro }}
            />
          ) : (
            <Stack spacing={0.5}>
              <RepositoryAccess
                repoUrl={accessRepoUrl(app, v)}
                slug={app.slug}
                appSlug={app.slug}
                value={v.access}
                onChange={(a) => set("access", a)}
              />
              {errors.access && (
                <Alert severity="error" role="alert">
                  {errors.access}
                </Alert>
              )}
              <Typography variant="caption" color="text.secondary">
                {fieldChanged(app, "access", v)
                  ? "access is tested on save; the next build uses it · "
                  : "for a private repository · "}
                <Link component={NextLink} href="/credentials">
                  manage credentials
                </Link>
              </Typography>
            </Stack>
          )}
        </SubBlock>
      </Stack>
    </SettingsSection>
  );
}
