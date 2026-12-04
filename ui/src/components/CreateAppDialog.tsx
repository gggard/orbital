"use client";

import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import Accordion from "@mui/material/Accordion";
import AccordionDetails from "@mui/material/AccordionDetails";
import AccordionSummary from "@mui/material/AccordionSummary";
import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import FormControlLabel from "@mui/material/FormControlLabel";
import MenuItem from "@mui/material/MenuItem";
import Stack from "@mui/material/Stack";
import Switch from "@mui/material/Switch";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useRouter } from "next/navigation";
import { useState } from "react";
import GroupPicker from "@/components/GroupPicker";
import RepositoryAccess from "@/components/RepositoryAccess";
import TagPicker from "@/components/TagPicker";
import { cloneApp, createApp, useMe } from "@/lib/api";
import { type RepositoryAccessChoice, choiceComplete, withRepositoryAccess } from "@/lib/gitcred";
import {
  PYTHON_TEMPLATES,
  healthPathError,
  startCommandError,
  templateFor,
} from "@/lib/pythonApps";
import { DATA_DIR, storageSizeError } from "@/lib/storage";
import type { AppCreate, AppOut, AppType } from "@/lib/types";
import { mono } from "@/theme";

const SLUG_RE = /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$/;
const PYTHON_VERSIONS = ["3.12"];

// The form's initial values: a new app's defaults, or a clone's source's settings.
function initialForm(source?: AppOut) {
  const blank = {
    repoUrl: "",
    branch: "main",
    appType: "streamlit" as AppType,
    mainFile: "streamlit_app.py",
    python: PYTHON_VERSIONS[0],
    pythonVersions: PYTHON_VERSIONS,
    buildCommand: "",
    outputDir: ".",
    startCommand: PYTHON_TEMPLATES[0].command,
    healthPath: PYTHON_TEMPLATES[0].healthPath,
    isPublic: true,
    groups: [] as string[],
    tags: [] as string[],
    storage: "",
    access: { mode: "none" } as RepositoryAccessChoice,
  };
  if (!source) return blank;
  const python = source.python_version ?? blank.python;
  return {
    repoUrl: source.repo_url,
    branch: source.branch,
    appType: source.app_type,
    mainFile: source.main_file ?? blank.mainFile,
    python,
    // the source's version stays selectable, even if no longer offered here
    pythonVersions: PYTHON_VERSIONS.includes(python)
      ? PYTHON_VERSIONS
      : [python, ...PYTHON_VERSIONS],
    buildCommand: source.build_command ?? "",
    outputDir: source.output_dir,
    startCommand: source.start_command ?? blank.startCommand,
    healthPath: source.health_path ?? blank.healthPath,
    isPublic: source.public,
    groups: source.allowed_groups,
    tags: source.tags,
    storage: source.storage_size ?? "",
    access: (source.git_credential_id
      ? { mode: "source" }
      : blank.access) as RepositoryAccessChoice,
  };
}

// The type-specific fields of the form, for the API.
function typeFields(
  appType: AppType,
  isClone: boolean,
  f: {
    buildCommand: string;
    outputDir: string;
    startCommand: string;
    healthPath: string;
    mainFile: string;
    python: string;
  },
) {
  if (appType === "static")
    return {
      // a clone's empty build command is none, not the source's
      build_command: f.buildCommand.trim() || (isClone ? null : undefined),
      output_dir: f.outputDir.trim() || ".",
    };
  if (appType === "python")
    return { start_command: f.startCommand.trim(), health_path: f.healthPath, python_version: f.python };
  return { main_file: f.mainFile.trim() || "streamlit_app.py", python_version: f.python };
}

// A clone of `source` (issue #385). What's left out is the source's, so a
// secret, volume or credential the form leaves out is an explicit null.
function saveClone(
  source: AppOut,
  body: AppCreate,
  credentialId: string | null | undefined,
  clonesSecrets: boolean,
) {
  const clone = {
    ...body,
    secrets_toml: clonesSecrets ? undefined : null,
    storage_size: body.storage_size || null,
  };
  return cloneApp(
    source.id,
    credentialId === undefined ? clone : { ...clone, git_credential_id: credentialId },
  );
}

// A new app, with the credential the form chose (null: none).
function saveNew(body: AppCreate, credentialId: string | null | undefined) {
  return createApp(credentialId ? { ...body, git_credential_id: credentialId } : body);
}

// What the dialog says, as a new app's or a clone's.
function dialogTexts(source?: AppOut) {
  if (!source)
    return {
      title: "Deploy a new app",
      action: "Deploy",
      storageNote: "",
      credentialSource: undefined,
      secretsSource: null,
    };
  return {
    title: `Clone ${source.slug}`,
    action: "Clone",
    storageNote: "a new, empty volume (data isn't copied): ",
    credentialSource: source.git_credential_name
      ? { slug: source.slug, credentialName: source.git_credential_name }
      : undefined,
    // the source whose secrets a clone may copy: a static site has none
    secretsSource: source.app_type === "static" ? null : source,
  };
}

// A clone's "copy the secrets" opt-out; a static clone takes none.
function CloneSecretsSwitch({
  slug,
  toStatic,
  checked,
  onChange,
}: Readonly<{
  slug: string;
  toStatic: boolean;
  checked: boolean;
  onChange: (checked: boolean) => void;
}>) {
  return (
    <FormControlLabel
      control={
        <Switch checked={checked} disabled={toStatic} onChange={(e) => onChange(e.target.checked)} />
      }
      label={
        <Typography variant="body2">
          {toStatic
            ? `A static site has no secrets: ${slug}'s aren't copied`
            : `Copy the secrets of ${slug}`}
        </Typography>
      }
    />
  );
}

// The New app dialog; with `source`, a clone of that app (issue #385): the
// form starts from its settings (the slug empty, the type selectable), and
// what the form doesn't show (owner groups, hibernation, polling, secrets)
// is the source's. Mount it afresh for each source: the form starts from it.
export default function CreateAppDialog({
  open,
  onClose,
  source,
}: {
  readonly open: boolean;
  readonly onClose: () => void;
  readonly source?: AppOut;
}) {
  const router = useRouter();
  const { data: me } = useMe();
  const mayPublish = me?.can_publish ?? true;
  const initial = initialForm(source);
  const pythonVersions = initial.pythonVersions;
  const [slug, setSlug] = useState("");
  const [repoUrl, setRepoUrl] = useState(initial.repoUrl);
  const [branch, setBranch] = useState(initial.branch);
  const [appType, setAppType] = useState<AppType>(initial.appType);
  const [mainFile, setMainFile] = useState(initial.mainFile);
  const [python, setPython] = useState(initial.python);
  const [buildCommand, setBuildCommand] = useState(initial.buildCommand);
  const [outputDir, setOutputDir] = useState(initial.outputDir);
  // python apps (issue #361): a framework template fills in the command
  const [startCommand, setStartCommand] = useState(initial.startCommand);
  const [healthPath, setHealthPath] = useState(initial.healthPath);
  const [isPublic, setIsPublic] = useState(initial.isPublic);
  const [groups, setGroups] = useState<string[]>(initial.groups);
  const [tags, setTags] = useState<string[]>(initial.tags);
  const [secrets, setSecrets] = useState("");
  // a clone copies the source's secrets, which the console doesn't show
  const [copySecrets, setCopySecrets] = useState(true);
  const [storage, setStorage] = useState(initial.storage);
  const [access, setAccess] = useState<RepositoryAccessChoice>(initial.access);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const isStatic = appType === "static";
  const isPython = appType === "python";
  const template = templateFor(startCommand);
  const commandError = isPython ? startCommandError(startCommand) : "";
  const healthError = isPython ? healthPathError(healthPath) : "";
  const slugOk = SLUG_RE.test(slug);
  // persistent storage (issue #360): Streamlit and python apps, where the platform offers it
  const offersStorage = !isStatic && !!me?.storage_enabled;
  const storageSize = offersStorage ? storage.trim() : "";
  const storageError = storageSize && storageSizeError(storageSize, null, me?.storage_max_size ?? null);
  const canSubmit =
    slugOk &&
    repoUrl.trim() !== "" &&
    choiceComplete(access, repoUrl) &&
    !storageError &&
    !commandError &&
    !healthError &&
    !busy;

  const texts = dialogTexts(source);
  // the source's secrets go with a clone unless the user opts out; a static site has none
  const clonesSecrets = !!texts.secretsSource && copySecrets && !isStatic;

  const chooseTemplate = (id: string) => {
    const chosen = PYTHON_TEMPLATES.find((t) => t.id === id) ?? PYTHON_TEMPLATES[0];
    // "custom" keeps what was typed, as a starting point
    if (chosen.command) setStartCommand(chosen.command);
    setHealthPath(chosen.healthPath);
  };

  const pythonSelect = (
    <TextField
      label="Python"
      size="small"
      select
      sx={{ minWidth: 100 }}
      value={python}
      onChange={(e) => setPython(e.target.value)}
    >
      {pythonVersions.map((v) => (
        <MenuItem key={v} value={v}>
          {v}
        </MenuItem>
      ))}
    </TextField>
  );

  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      const effectivePublic = isPublic && mayPublish;
      const body = {
        slug,
        repo_url: repoUrl.trim(),
        branch: branch.trim() || "main",
        app_type: appType,
        ...typeFields(appType, !!source, {
          buildCommand,
          outputDir,
          startCommand,
          healthPath,
          mainFile,
          python,
        }),
        public: effectivePublic,
        allowed_groups: effectivePublic ? [] : groups,
        tags,
        secrets_toml: isStatic ? undefined : secrets.trim() || undefined,
        storage_size: storageSize || undefined,
      };
      // a new credential is created first; the app's creation tests its access
      const save = (credentialId: string | null | undefined) =>
        source ? saveClone(source, body, credentialId, clonesSecrets) : saveNew(body, credentialId);
      const app = await withRepositoryAccess(access, repoUrl, me?.groups ?? [], save);
      onClose();
      router.push(`/apps/${app.id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onClose={onClose} maxWidth="sm" fullWidth>
      <DialogTitle>{texts.title}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ mt: 1 }}>
          {error && <Alert severity="error">{error}</Alert>}
          <TextField
            label="Slug"
            required
            size="small"
            value={slug}
            onChange={(e) => setSlug(e.target.value.toLowerCase())}
            error={slug !== "" && !slugOk}
            helperText={`the app URL becomes <slug>.<apps-domain>${
              slug && !slugOk ? " — lowercase letters, digits and dashes only" : ""
            }`}
          />
          <TextField
            label="Git repository URL"
            required
            size="small"
            placeholder="https://github.com/org/repo"
            value={repoUrl}
            onChange={(e) => setRepoUrl(e.target.value)}
          />
          <RepositoryAccess
            repoUrl={repoUrl}
            slug={slug}
            source={texts.credentialSource}
            value={access}
            onChange={setAccess}
          />
          <Stack direction="row" spacing={2}>
            <TextField
              label="Branch"
              size="small"
              fullWidth
              value={branch}
              onChange={(e) => setBranch(e.target.value)}
            />
            <TextField
              label="App type"
              size="small"
              select
              sx={{ minWidth: 170 }}
              value={appType}
              onChange={(e) => setAppType(e.target.value as AppType)}
            >
              <MenuItem value="streamlit">Streamlit</MenuItem>
              <MenuItem value="python">Python web app</MenuItem>
              <MenuItem value="static">Static site</MenuItem>
            </TextField>
          </Stack>
          {isPython && (
            <>
              <Stack direction="row" spacing={2}>
                <TextField
                  label="Framework"
                  size="small"
                  select
                  fullWidth
                  value={template.id}
                  onChange={(e) => chooseTemplate(e.target.value)}
                  helperText={template.hint}
                >
                  {PYTHON_TEMPLATES.map((t) => (
                    <MenuItem key={t.id} value={t.id}>
                      {t.label}
                    </MenuItem>
                  ))}
                </TextField>
                {pythonSelect}
              </Stack>
              <TextField
                label="Start command"
                required
                size="small"
                fullWidth
                value={startCommand}
                onChange={(e) => setStartCommand(e.target.value)}
                error={!!commandError}
                helperText={
                  commandError ||
                  "run from the repository root, without a shell; serve HTTP on $PORT, all interfaces"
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
                helperText={healthError || "must answer 200 once the app is ready"}
              />
            </>
          )}
          {isStatic && (
            <Stack direction="row" spacing={2}>
              <TextField
                label="Build command (optional)"
                size="small"
                fullWidth
                placeholder="npm run build"
                value={buildCommand}
                onChange={(e) => setBuildCommand(e.target.value)}
                helperText="leave empty to serve the repo's files as-is"
              />
              <TextField
                label="Output directory"
                size="small"
                fullWidth
                value={outputDir}
                onChange={(e) => setOutputDir(e.target.value)}
              />
            </Stack>
          )}
          {appType === "streamlit" && (
            <Stack direction="row" spacing={2}>
              <TextField
                label="Main file"
                size="small"
                fullWidth
                value={mainFile}
                onChange={(e) => setMainFile(e.target.value)}
              />
              {pythonSelect}
            </Stack>
          )}
          <TagPicker
            value={tags}
            onChange={setTags}
            helperText="type to search existing tags or add a new one and press Enter"
          />
          <FormControlLabel
            control={
              <Switch
                checked={isPublic && mayPublish}
                disabled={!mayPublish}
                onChange={(e) => setIsPublic(e.target.checked)}
              />
            }
            label={
              <Typography variant="body2">
                {mayPublish
                  ? "Public — anyone with the URL can open the app"
                  : "Public sharing is restricted to specific groups on this platform"}
              </Typography>
            }
          />
          {!(isPublic && mayPublish) && (
            <GroupPicker
              value={groups}
              onChange={setGroups}
              label="Allowed groups"
              helperText="type to filter or add a group and press Enter — empty means any signed-in user"
            />
          )}
          {offersStorage && (
            <TextField
              label="Persistent storage (optional)"
              size="small"
              placeholder="e.g. 1Gi"
              value={storage}
              onChange={(e) => setStorage(e.target.value)}
              error={!!storageError}
              helperText={
                storageError ||
                texts.storageNote +
                `a volume of the app's own at ${DATA_DIR} ($ORBITAL_DATA_DIR), up to ${me?.storage_max_size}: ` +
                  "it can grow later, never shrink, and is deleted with the app"
              }
            />
          )}
          {texts.secretsSource && (
            <CloneSecretsSwitch
              slug={texts.secretsSource.slug}
              toStatic={isStatic}
              checked={clonesSecrets}
              onChange={setCopySecrets}
            />
          )}
          {!source && !isStatic && (
            <Accordion variant="outlined" disableGutters>
              <AccordionSummary expandIcon={<ExpandMoreIcon />}>
                <Typography variant="body2">Secrets (optional)</Typography>
              </AccordionSummary>
              <AccordionDetails>
                <TextField
                  fullWidth
                  multiline
                  minRows={5}
                  placeholder={'api_key = "..."\n\n[db]\nhost = "..."'}
                  value={secrets}
                  onChange={(e) => setSecrets(e.target.value)}
                  slotProps={{
                    input: { sx: { fontFamily: mono, fontSize: "0.8rem" } },
                  }}
                  helperText={
                    isPython
                      ? "TOML, in the file $ORBITAL_SECRETS_FILE names"
                      : "TOML, exposed to the app via st.secrets"
                  }
                />
              </AccordionDetails>
            </Accordion>
          )}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" loading={busy} disabled={!canSubmit} onClick={submit}>
          {texts.action}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
