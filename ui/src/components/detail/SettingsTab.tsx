"use client";

import SaveIcon from "@mui/icons-material/Save";
import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import MenuItem from "@mui/material/MenuItem";
import Stack from "@mui/material/Stack";
import Switch from "@mui/material/Switch";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useRouter } from "next/navigation";
import { useState } from "react";
import ConfirmDialog from "@/components/ConfirmDialog";
import CopyField from "@/components/CopyField";
import RepositoryAccess from "@/components/RepositoryAccess";
import TagPicker from "@/components/TagPicker";
import { deleteApp, deleteWebhookSecret, patchApp, rotateWebhookSecret, useMe } from "@/lib/api";
import {
  type RepositoryAccessChoice,
  choiceComplete,
  choiceFor,
  repoLocation,
  withRepositoryAccess,
} from "@/lib/gitcred";
import {
  DATA_DIR,
  storageChanged,
  storageSizeError,
  volumeDeletionWarning,
} from "@/lib/storage";
import { healthPathError, startCommandError } from "@/lib/pythonApps";
import { mono } from "@/theme";
import type { AppOut } from "@/lib/types";

const PYTHON_VERSIONS = ["3.12"];

// trims to at most 1 decimal, e.g. 10 -> "10", 0.5 -> "0.5"
const fmt = (n: number) => (Number.isInteger(n) ? String(n) : n.toFixed(1));

export interface SourceFieldValues {
  // another repository (issue #384); left out: the app's
  repoUrl?: string;
  branch: string;
  mainFile: string;
  python: string;
  buildCommand: string;
  outputDir: string;
  // python apps (issue #361)
  startCommand?: string;
  healthPath?: string;
}

/** Whether the Source card names another repository (issue #384). */
export function computeRepoChanged(app: AppOut, fields: SourceFieldValues): boolean {
  return (fields.repoUrl ?? app.repo_url).trim() !== app.repo_url;
}

/** An error for the repository URL field, or "" (the server checks it again). */
export function repoUrlError(url: string): string {
  if (!url.trim()) return "enter the repository URL";
  return repoLocation(url) ? "" : "a remote git URL: https://host/path, ssh://host/path or user@host:path";
}

/** A python app's changes that need a rebuild (the health path only restarts it). */
export function computeRebuild(app: AppOut, fields: SourceFieldValues): boolean {
  return (
    computeRepoChanged(app, fields) ||
    fields.branch !== app.branch ||
    fields.python !== (app.python_version ?? "") ||
    (fields.startCommand ?? "").trim() !== (app.start_command ?? "")
  );
}

export function computeDirty(app: AppOut, isStatic: boolean, fields: SourceFieldValues): boolean {
  if (computeRepoChanged(app, fields)) return true;
  if (app.app_type === "python") {
    return computeRebuild(app, fields) || (fields.healthPath ?? "") !== (app.health_path ?? "");
  }
  if (isStatic) {
    return (
      fields.branch !== app.branch ||
      fields.buildCommand !== (app.build_command ?? "") ||
      fields.outputDir !== app.output_dir
    );
  }
  return (
    fields.branch !== app.branch ||
    fields.mainFile !== (app.main_file ?? "") ||
    fields.python !== (app.python_version ?? "")
  );
}

export function computeAccessDirty(app: AppOut, access: RepositoryAccessChoice): boolean {
  if (access.mode === "new") return true;
  return (access.mode === "existing" ? access.id : null) !== app.git_credential_id;
}

export function computeHibernateDirty(
  app: AppOut,
  hibernateEnabled: boolean,
  hibernateHours: string,
): boolean {
  return (
    hibernateEnabled !== app.hibernate_enabled ||
    (hibernateHours !== "" && Number(hibernateHours) * 3600 !== app.hibernate_after_seconds)
  );
}

export function computePollDirty(app: AppOut, pollEnabled: boolean, pollMinutes: string): boolean {
  return (
    pollEnabled !== app.poll_enabled ||
    (pollMinutes !== "" && Number(pollMinutes) * 60 !== app.poll_interval_seconds)
  );
}

// Shared helper text for the poll-interval and hibernate-timeout fields: an
// error message when the value is out of range, otherwise the platform
// default/limit (or a generic hint if neither is known yet).
export function intervalHelperText(outOfRange: string | false, hints: (string | false)[]): string {
  if (outOfRange) return outOfRange;
  return hints.filter(Boolean).join(" · ") || "leave blank to use the platform default";
}

// The optional webhook secret (#365): once set, deliveries must carry the git
// host's signature. The secret is shown once, right after it's generated.
export function WebhookSecret({
  app,
  onSaved,
}: Readonly<{ app: AppOut; onSaved: (msg: string) => void }>) {
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [confirmRemove, setConfirmRemove] = useState(false);

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  const generate = () =>
    run(async () => {
      setSecret((await rotateWebhookSecret(app.id)).secret);
      onSaved("webhook secret generated");
    });
  const remove = () =>
    run(async () => {
      setConfirmRemove(false);
      setSecret("");
      await deleteWebhookSecret(app.id);
      onSaved("webhook secret removed");
    });

  return (
    <Stack spacing={1} sx={{ mt: 2 }}>
      <Typography variant="subtitle2">Webhook secret</Typography>
      <Typography variant="body2" color="text.secondary">
        {app.webhook_secret_set
          ? "Deliveries must be signed with this app's webhook secret; unsigned ones are refused."
          : "Optional: with a secret, only deliveries signed by your git host are accepted."}
      </Typography>
      {secret && (
        <Alert severity="info">
          Paste it into the webhook&apos;s <b>Secret</b> field (GitHub, Gitea) or <b>Secret token</b>{" "}
          (GitLab) now: it won&apos;t be shown again.
          <CopyField value={secret} />
        </Alert>
      )}
      {error && <Alert severity="error">{error}</Alert>}
      <Stack direction="row" spacing={1}>
        <Button variant="outlined" loading={busy} onClick={generate}>
          {app.webhook_secret_set ? "Rotate secret" : "Generate secret"}
        </Button>
        {app.webhook_secret_set && (
          <Button color="error" disabled={busy} onClick={() => setConfirmRemove(true)}>
            Remove secret
          </Button>
        )}
      </Stack>
      <ConfirmDialog
        open={confirmRemove}
        title="Remove the webhook secret?"
        text="Unsigned deliveries to the webhook URL will redeploy the app again."
        confirmLabel="Remove"
        onConfirm={remove}
        onClose={() => setConfirmRemove(false)}
      />
    </Stack>
  );
}

// Persistent storage (issue #360): added or grown, never shrunk; either
// restarts the app on its volume (a sleeping app gets it when it wakes).
export function PersistentStorage({
  app,
  onSaved,
}: Readonly<{ app: AppOut; onSaved: (msg: string) => void }>) {
  const { data: me } = useMe();
  const [size, setSize] = useState(app.storage_size ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const changed = storageChanged(app, size);
  const sizeError = changed ? storageSizeError(size, app.storage_size, me?.storage_max_size ?? null) : "";
  const offered = !!me?.storage_enabled;

  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const saved = await patchApp(app.id, { storage_size: size.trim() });
      setSize(saved.storage_size ?? "");
      onSaved(
        `${app.storage_size ? "volume grown" : "persistent storage added"} — ` +
          (saved.restart_pending ? "the app restarts on it" : "the app gets it when it next starts"),
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card>
      <CardContent>
        <Typography variant="h6" gutterBottom>
          Persistent storage
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          {app.storage_size ? (
            <>
              A <b>{app.storage_size}</b> volume of the app&apos;s own, at <b>{DATA_DIR}</b>{" "}
              (<code>$ORBITAL_DATA_DIR</code>). Its files survive restarts, redeploys and
              hibernation; deleting the app deletes them.
            </>
          ) : (
            <>
              A volume of the app&apos;s own at <b>{DATA_DIR}</b> (<code>$ORBITAL_DATA_DIR</code>),
              for files that must survive restarts, redeploys and hibernation. The rest of the
              container&apos;s filesystem starts empty every time.
            </>
          )}
        </Typography>
        {error && (
          <Alert severity="error" sx={{ mb: 2 }}>
            {error}
          </Alert>
        )}
        {offered ? (
          <Stack spacing={2}>
            <TextField
              label={app.storage_size ? "Size" : "Size (e.g. 1Gi)"}
              size="small"
              sx={{ maxWidth: 260 }}
              value={size}
              onChange={(e) => setSize(e.target.value)}
              error={!!sizeError}
              helperText={
                sizeError ||
                `${app.storage_size ? "can grow, never shrink" : "it can grow later, never shrink"}` +
                  (me?.storage_max_size ? ` · maximum: ${me.storage_max_size}` : "")
              }
            />
            <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
              <Button
                variant="contained"
                startIcon={<SaveIcon />}
                disabled={!changed || !!sizeError}
                loading={busy}
                onClick={save}
              >
                {app.storage_size ? "Grow" : "Add storage"}
              </Button>
              {changed && !sizeError && (
                <Typography variant="caption" color="text.secondary">
                  the app restarts, with a few seconds of downtime
                </Typography>
              )}
            </Stack>
          </Stack>
        ) : (
          <Typography variant="body2" color="text.secondary">
            This platform doesn&apos;t offer persistent storage
            {app.storage_size ? " to new apps, so the volume can't grow." : "."}
          </Typography>
        )}
      </CardContent>
    </Card>
  );
}

function PythonFields({
  startCommand,
  setStartCommand,
  healthPath,
  setHealthPath,
}: Readonly<{
  startCommand: string;
  setStartCommand: (v: string) => void;
  healthPath: string;
  setHealthPath: (v: string) => void;
}>) {
  const commandError = startCommandError(startCommand);
  const healthError = healthPathError(healthPath);
  return (
    <>
      <TextField
        label="Start command"
        size="small"
        fullWidth
        value={startCommand}
        onChange={(e) => setStartCommand(e.target.value)}
        error={!!commandError}
        helperText={
          commandError || "run from the repository root, without a shell; serve HTTP on $PORT"
        }
        slotProps={{ input: { sx: { fontFamily: mono, fontSize: "0.85rem" } } }}
      />
      <TextField
        label="Health check path"
        size="small"
        fullWidth
        value={healthPath}
        onChange={(e) => setHealthPath(e.target.value)}
        error={!!healthError}
        helperText={healthError || "changing it restarts the app, without a rebuild"}
      />
    </>
  );
}

function SourceFields({
  app,
  isStatic,
  branch,
  setBranch,
  mainFile,
  setMainFile,
  python,
  setPython,
  buildCommand,
  setBuildCommand,
  outputDir,
  setOutputDir,
}: Readonly<{
  app: AppOut;
  isStatic: boolean;
  branch: string;
  setBranch: (v: string) => void;
  mainFile: string;
  setMainFile: (v: string) => void;
  python: string;
  setPython: (v: string) => void;
  buildCommand: string;
  setBuildCommand: (v: string) => void;
  outputDir: string;
  setOutputDir: (v: string) => void;
}>) {
  return (
    <>
      <TextField
        label="Branch"
        size="small"
        fullWidth
        value={branch}
        onChange={(e) => setBranch(e.target.value)}
      />
      {isStatic ? (
        <>
          <TextField
            label="Build command (optional)"
            size="small"
            fullWidth
            placeholder="npm run build"
            value={buildCommand}
            onChange={(e) => setBuildCommand(e.target.value)}
          />
          <TextField
            label="Output directory"
            size="small"
            fullWidth
            value={outputDir}
            onChange={(e) => setOutputDir(e.target.value)}
          />
        </>
      ) : (
        <>
          {app.app_type === "streamlit" && (
            <TextField
              label="Main file"
              size="small"
              fullWidth
              value={mainFile}
              onChange={(e) => setMainFile(e.target.value)}
            />
          )}
          <TextField
            label="Python"
            size="small"
            select
            sx={{ minWidth: 100 }}
            value={python}
            onChange={(e) => setPython(e.target.value)}
          >
            {[...new Set([...PYTHON_VERSIONS, app.python_version ?? PYTHON_VERSIONS[0]])].map((v) => (
              <MenuItem key={v} value={v}>
                {v}
              </MenuItem>
            ))}
          </TextField>
        </>
      )}
    </>
  );
}

export default function SettingsTab({
  app,
  onSaved,
}: Readonly<{
  app: AppOut;
  onSaved: (msg: string) => void;
}>) {
  const router = useRouter();
  const { data: me } = useMe();
  const isStatic = app.app_type === "static";
  const [repoUrl, setRepoUrl] = useState(app.repo_url);
  const [branch, setBranch] = useState(app.branch);
  const [mainFile, setMainFile] = useState(app.main_file ?? "");
  const [python, setPython] = useState(app.python_version ?? PYTHON_VERSIONS[0]);
  const [buildCommand, setBuildCommand] = useState(app.build_command ?? "");
  const [outputDir, setOutputDir] = useState(app.output_dir);
  const isPython = app.app_type === "python";
  const [startCommand, setStartCommand] = useState(app.start_command ?? "");
  const [healthPath, setHealthPath] = useState(app.health_path ?? "/");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const [tags, setTags] = useState<string[]>(app.tags);
  const [tagsError, setTagsError] = useState("");
  const [tagsBusy, setTagsBusy] = useState(false);
  const tagsDirty = JSON.stringify(tags) !== JSON.stringify(app.tags);

  const [hibernateEnabled, setHibernateEnabled] = useState(app.hibernate_enabled);
  const [hibernateHours, setHibernateHours] = useState(
    app.hibernate_after_seconds ? String(app.hibernate_after_seconds / 3600) : "",
  );
  const [hibernateBusy, setHibernateBusy] = useState(false);
  const [hibernateError, setHibernateError] = useState("");

  const [pollEnabled, setPollEnabled] = useState(app.poll_enabled);
  const [pollMinutes, setPollMinutes] = useState(
    app.poll_interval_seconds ? String(app.poll_interval_seconds / 60) : "",
  );
  const [pollBusy, setPollBusy] = useState(false);
  const [pollError, setPollError] = useState("");

  const [access, setAccess] = useState<RepositoryAccessChoice>(choiceFor(app.git_credential_id));
  const [accessBusy, setAccessBusy] = useState(false);
  const [accessError, setAccessError] = useState("");
  const accessDirty = computeAccessDirty(app, access);

  const sourceFields = {
    repoUrl,
    branch,
    mainFile,
    python,
    buildCommand,
    outputDir,
    startCommand,
    healthPath,
  };
  const dirty = computeDirty(app, isStatic, sourceFields);
  const rebuild = !isPython || computeRebuild(app, sourceFields);
  // another repository: saved with the repository access chosen for it,
  // which the server checks against the new URL
  const repoChanged = computeRepoChanged(app, sourceFields);
  const repoError = repoUrlError(repoUrl);
  const accessRepoUrl = repoChanged && !repoError ? repoUrl.trim() : app.repo_url;
  const accessIncomplete = accessDirty && !choiceComplete(access, accessRepoUrl);
  const pythonInvalid =
    isPython && (!!startCommandError(startCommand) || !!healthPathError(healthPath));
  const hibernateDirty = computeHibernateDirty(app, hibernateEnabled, hibernateHours);
  const pollDirty = computePollDirty(app, pollEnabled, pollMinutes);

  const pollDefaultMinutes = me ? me.git_poll_default_interval_seconds / 60 : null;
  const pollMinMinutes = me ? me.git_poll_min_interval_seconds / 60 : null;
  const pollBelowMin =
    pollMinutes !== "" && pollMinMinutes !== null && Number(pollMinutes) < pollMinMinutes;

  const hibernateDefaultHours = me ? me.hibernation_timeout_seconds / 3600 : null;
  const hibernateMaxHours = me ? me.hibernation_max_timeout_seconds / 3600 : null;
  const hibernateAboveMax =
    hibernateHours !== "" && hibernateMaxHours !== null && Number(hibernateHours) > hibernateMaxHours;

  const webhookUrl =
    typeof window !== "undefined" ? `${window.location.origin}${app.webhook_path}` : app.webhook_path;

  const save = async () => {
    setBusy(true);
    setError("");
    try {
      let body;
      if (isStatic) body = { branch, build_command: buildCommand || undefined, output_dir: outputDir };
      else if (isPython)
        body = {
          branch,
          python_version: python,
          start_command: startCommand.trim(),
          health_path: healthPath,
        };
      else body = { branch, main_file: mainFile, python_version: python };
      if (repoChanged) {
        const url = repoUrl.trim();
        const saved = await withRepositoryAccess(access, url, me?.groups ?? [], (credentialId) =>
          // the access only if it changed: an unchanged credential is checked as is
          patchApp(app.id, { ...body, repo_url: url, ...(accessDirty && { git_credential_id: credentialId }) }),
        );
        setAccess(choiceFor(saved.git_credential_id));
      } else {
        await patchApp(app.id, body);
      }
      onSaved(rebuild ? "settings saved — rebuild scheduled" : "settings saved — restart scheduled");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const saveTags = async () => {
    setTagsBusy(true);
    setTagsError("");
    try {
      await patchApp(app.id, { tags });
      onSaved("tags saved");
    } catch (e) {
      setTagsError(e instanceof Error ? e.message : String(e));
    } finally {
      setTagsBusy(false);
    }
  };

  const saveHibernation = async () => {
    setHibernateBusy(true);
    setHibernateError("");
    try {
      await patchApp(app.id, {
        hibernate_enabled: hibernateEnabled,
        ...(hibernateHours !== "" && { hibernate_after_seconds: Math.round(Number(hibernateHours) * 3600) }),
      });
      onSaved("hibernation settings saved");
    } catch (e) {
      setHibernateError(e instanceof Error ? e.message : String(e));
    } finally {
      setHibernateBusy(false);
    }
  };

  const saveAccess = async () => {
    setAccessBusy(true);
    setAccessError("");
    try {
      // an explicit null detaches the credential
      const saved = await withRepositoryAccess(access, app.repo_url, me?.groups ?? [], (credentialId) =>
        patchApp(app.id, { git_credential_id: credentialId }),
      );
      setAccess(choiceFor(saved.git_credential_id));
      onSaved("repository access saved — redeploy to build with it");
    } catch (e) {
      setAccessError(e instanceof Error ? e.message : String(e));
    } finally {
      setAccessBusy(false);
    }
  };

  const savePolling = async () => {
    setPollBusy(true);
    setPollError("");
    try {
      await patchApp(app.id, {
        poll_enabled: pollEnabled,
        ...(pollMinutes !== "" && { poll_interval_seconds: Math.round(Number(pollMinutes) * 60) }),
      });
      onSaved("auto-update settings saved");
    } catch (e) {
      setPollError(e instanceof Error ? e.message : String(e));
    } finally {
      setPollBusy(false);
    }
  };

  return (
    <Stack spacing={3} sx={{ maxWidth: 640 }}>
      <Card>
        <CardContent>
          <Typography variant="h6" gutterBottom>
            Tags
          </Typography>
          {tagsError && (
            <Alert severity="error" sx={{ mb: 2 }}>
              {tagsError}
            </Alert>
          )}
          <Stack spacing={2}>
            <TagPicker
              value={tags}
              onChange={setTags}
              helperText="type to search existing tags or add a new one and press Enter"
            />
            <Stack direction="row">
              <Button
                variant="contained"
                startIcon={<SaveIcon />}
                disabled={!tagsDirty}
                loading={tagsBusy}
                onClick={saveTags}
              >
                Save
              </Button>
            </Stack>
          </Stack>
        </CardContent>
      </Card>

      <Card>
        <CardContent>
          <Typography variant="h6" gutterBottom>
            Source
          </Typography>
          {error && (
            <Alert severity="error" sx={{ mb: 2 }}>
              {error}
            </Alert>
          )}
          <Stack spacing={2}>
            <TextField
              label="Repository"
              size="small"
              fullWidth
              value={repoUrl}
              onChange={(e) => setRepoUrl(e.target.value)}
              error={repoChanged && !!repoError}
              helperText={
                repoChanged && repoError
                  ? repoError
                  : "changing it rebuilds the app from the new repository"
              }
              slotProps={{ input: { sx: { fontFamily: mono, fontSize: "0.85rem" } } }}
            />
            {repoChanged && !repoError && (
              <Alert severity="info" variant="outlined">
                The app will be rebuilt from the branch head of the new repository (a pinned app is
                unpinned), and its earlier builds can no longer be redeployed. Repository access,
                below, is checked against the new URL when you save. The webhook URL stays the same:
                remove it from the old repository.
              </Alert>
            )}
            <Stack direction="row" spacing={2}>
              <SourceFields
                app={app}
                isStatic={isStatic}
                branch={branch}
                setBranch={setBranch}
                mainFile={mainFile}
                setMainFile={setMainFile}
                python={python}
                setPython={setPython}
                buildCommand={buildCommand}
                setBuildCommand={setBuildCommand}
                outputDir={outputDir}
                setOutputDir={setOutputDir}
              />
            </Stack>
            {isPython && (
              <PythonFields
                startCommand={startCommand}
                setStartCommand={setStartCommand}
                healthPath={healthPath}
                setHealthPath={setHealthPath}
              />
            )}
            <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
              <Button
                variant="contained"
                startIcon={<SaveIcon />}
                disabled={!dirty || pythonInvalid || (repoChanged && (!!repoError || accessIncomplete))}
                loading={busy}
                onClick={save}
              >
                Save
              </Button>
              {dirty && (
                <Typography variant="caption" color="text.secondary">
                  {rebuild ? "saving triggers a rebuild + redeploy" : "saving restarts the app"}
                </Typography>
              )}
            </Stack>
          </Stack>
        </CardContent>
      </Card>

      {!isStatic && (me?.storage_enabled || app.storage_size) && (
        <PersistentStorage app={app} onSaved={onSaved} />
      )}

      <Card>
        <CardContent>
          <Typography variant="h6" gutterBottom>
            Repository access
          </Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
            The credential builds and polling use to read <b>{accessRepoUrl}</b>, if it&apos;s a
            private repository.
          </Typography>
          {accessError && (
            <Alert severity="error" sx={{ mb: 2 }}>
              {accessError}
            </Alert>
          )}
          <Stack spacing={2}>
            <RepositoryAccess
              repoUrl={accessRepoUrl}
              slug={app.slug}
              appSlug={app.slug}
              value={access}
              onChange={setAccess}
            />
            <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
              <Button
                variant="contained"
                startIcon={<SaveIcon />}
                disabled={repoChanged || !accessDirty || !choiceComplete(access, app.repo_url)}
                loading={accessBusy}
                onClick={saveAccess}
              >
                Save
              </Button>
              {repoChanged ? (
                <Typography variant="caption" color="text.secondary">
                  saved with the new repository (Source, above)
                </Typography>
              ) : accessDirty && (
                <Typography variant="caption" color="text.secondary">
                  access is tested on save; the next build uses it
                </Typography>
              )}
            </Stack>
          </Stack>
        </CardContent>
      </Card>

      <Card>
        <CardContent>
          <Typography variant="h6" gutterBottom>
            Deploy webhook
          </Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
            Add this URL as a push webhook (GitHub / GitLab / Gitea) to redeploy on every
            push to <b>{app.branch}</b>; pushes to other branches are ignored:
          </Typography>
          <CopyField value={webhookUrl} />
          <WebhookSecret app={app} onSaved={onSaved} />
        </CardContent>
      </Card>

      <Card>
        <CardContent>
          <Typography variant="h6" gutterBottom>
            Poll for updates
          </Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
            Fallback for git hosts that can&apos;t deliver the webhook above: periodically
            check <b>{app.branch}</b> for new commits and redeploy if it has moved.
          </Typography>
          {pollError && (
            <Alert severity="error" sx={{ mb: 2 }}>
              {pollError}
            </Alert>
          )}
          <Stack spacing={2}>
            <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
              <Switch checked={pollEnabled} onChange={(e) => setPollEnabled(e.target.checked)} />
              <Typography variant="body2">Enable polling</Typography>
            </Stack>
            {pollEnabled && (
              <TextField
                label="Check interval (minutes)"
                type="number"
                size="small"
                sx={{ maxWidth: 260 }}
                placeholder={pollDefaultMinutes !== null ? fmt(pollDefaultMinutes) : "platform default"}
                value={pollMinutes}
                onChange={(e) => setPollMinutes(e.target.value)}
                error={pollBelowMin}
                slotProps={{ htmlInput: { min: pollMinMinutes ?? undefined } }}
                helperText={intervalHelperText(
                  pollBelowMin && `must be at least ${fmt(pollMinMinutes!)} min (platform minimum)`,
                  [
                    pollDefaultMinutes !== null && `platform default: ${fmt(pollDefaultMinutes)} min`,
                    pollMinMinutes !== null && `minimum: ${fmt(pollMinMinutes)} min`,
                  ],
                )}
              />
            )}
            <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
              <Button
                variant="contained"
                startIcon={<SaveIcon />}
                disabled={!pollDirty || pollBelowMin}
                loading={pollBusy}
                onClick={savePolling}
              >
                Save
              </Button>
            </Stack>
          </Stack>
        </CardContent>
      </Card>

      <Card>
        <CardContent>
          <Typography variant="h6" gutterBottom>
            Hibernation
          </Typography>
          {hibernateError && (
            <Alert severity="error" sx={{ mb: 2 }}>
              {hibernateError}
            </Alert>
          )}
          <Stack spacing={2}>
            <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
              <Switch
                checked={hibernateEnabled}
                onChange={(e) => setHibernateEnabled(e.target.checked)}
              />
              <Typography variant="body2">
                Sleep when idle (scales to zero, wakes automatically on the next visit)
              </Typography>
            </Stack>
            {hibernateEnabled && (
              <TextField
                label="Idle timeout (hours)"
                type="number"
                size="small"
                sx={{ maxWidth: 260 }}
                placeholder={hibernateDefaultHours !== null ? fmt(hibernateDefaultHours) : "platform default"}
                value={hibernateHours}
                onChange={(e) => setHibernateHours(e.target.value)}
                error={hibernateAboveMax}
                slotProps={{ htmlInput: { max: hibernateMaxHours ?? undefined } }}
                helperText={intervalHelperText(
                  hibernateAboveMax && `must be at most ${fmt(hibernateMaxHours!)}h (platform maximum)`,
                  [
                    hibernateDefaultHours !== null && `platform default: ${fmt(hibernateDefaultHours)}h`,
                    hibernateMaxHours !== null && `maximum: ${fmt(hibernateMaxHours)}h`,
                  ],
                )}
              />
            )}
            <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
              <Button
                variant="contained"
                startIcon={<SaveIcon />}
                disabled={!hibernateDirty || hibernateAboveMax}
                loading={hibernateBusy}
                onClick={saveHibernation}
              >
                Save
              </Button>
            </Stack>
          </Stack>
        </CardContent>
      </Card>

      <Card sx={{ borderColor: "error.main" }}>
        <CardContent>
          <Typography variant="h6" color="error" gutterBottom>
            Danger zone
          </Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
            Deleting removes the app, its builds, images and secrets
            {app.storage_size ? ", and its persistent volume with all its data" : ""}. This cannot
            be undone.
          </Typography>
          <Button variant="outlined" color="error" onClick={() => setConfirmDelete(true)}>
            Delete this app
          </Button>
        </CardContent>
      </Card>

      <ConfirmDialog
        open={confirmDelete}
        title={`Delete ${app.slug}?`}
        text={`${volumeDeletionWarning(app).trim()} Type the app slug ("${app.slug}") to confirm deletion.`.trim()}
        confirmLabel="Delete forever"
        requireText={app.slug}
        onClose={() => setConfirmDelete(false)}
        onConfirm={async () => {
          setConfirmDelete(false);
          await deleteApp(app.id);
          router.push("/");
        }}
      />
    </Stack>
  );
}
