"use client";

import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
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
import { useTheme } from "@mui/material/styles";
import useMediaQuery from "@mui/material/useMediaQuery";
import { useRouter } from "next/navigation";
import { type KeyboardEvent, type ReactNode, useState } from "react";
import ChoiceCards from "@/components/create-app/ChoiceCards";
import RepoCheck from "@/components/create-app/RepoCheck";
import SettingsRow from "@/components/create-app/SettingsRow";
import { TomlLink, TomlPreview } from "@/components/create-app/TomlPreview";
import {
  SLUG_RE,
  appUrlFor,
  isRepoUrl,
  orbitalToml,
  secretsSummary,
  slugFromRepo,
} from "@/components/create-app/repo";
import { useRepoInspection } from "@/components/create-app/useRepoInspection";
import GroupPicker from "@/components/GroupPicker";
import RepositoryAccess from "@/components/RepositoryAccess";
import TagPicker from "@/components/TagPicker";
import {
  type RepoInspectOut,
  cloneApp,
  createApp,
  useApps,
  useGitCredentials,
  useMe,
} from "@/lib/api";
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

const PYTHON_VERSIONS = ["3.12"];
const DEFAULT_MAIN_FILE = "streamlit_app.py";

// The form's initial values: a new app's defaults, or a clone's source's settings.
function initialForm(source?: AppOut) {
  const blank = {
    repoUrl: "",
    branch: "main",
    appType: "streamlit" as AppType,
    mainFile: DEFAULT_MAIN_FILE,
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
  return { main_file: f.mainFile.trim() || DEFAULT_MAIN_FILE, python_version: f.python };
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
      intro: "Paste a repository; Orbital fills in the rest from what it finds there.",
      action: (name: string) => (name ? `Deploy ${name}` : "Deploy"),
      storageNote: "",
      credentialSource: undefined,
      secretsSource: null,
    };
  return {
    title: `Clone ${source.slug}`,
    intro: `A new app from ${source.slug}'s settings: give it a name.`,
    action: (name: string) => (name ? `Clone as ${name}` : "Clone"),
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

const TYPE_CHOICES: { value: AppType; title: string; description: ReactNode }[] = [
  {
    value: "streamlit",
    title: "Streamlit",
    description: (
      <>
        a script run by <span style={{ fontFamily: mono }}>streamlit run</span>
      </>
    ),
  },
  { value: "python", title: "Python web app", description: "Gradio, Dash, FastAPI… with a start command" },
  { value: "static", title: "Static site", description: "built HTML, optional build command" },
];

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

// what the detection found that the form takes, for the repository URL it was for
interface Found {
  repoUrl: string;
  result: RepoInspectOut;
}

// The New app dialog (issue #406: repository first); with `source`, a clone
// of that app (issue #385): the form starts from its settings (the name
// empty, the type selectable), and what the form doesn't show (owner groups,
// hibernation, polling, secrets) is the source's. Mount it afresh for each
// source: the form starts from it.
//
// The repository is inspected as it's typed (POST /repos/inspect): the name,
// app type, main file and branch follow what's found until the user sets
// them. The check never blocks the deploy.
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
  const theme = useTheme();
  const fullScreen = useMediaQuery(theme.breakpoints.down("sm"));
  const { data: me } = useMe();
  const { data: apps } = useApps();
  // not fetched while closed: the apps page keeps the dialog mounted, for viewers too
  const { data: credentials = [] } = useGitCredentials(open);
  const mayPublish = me?.can_publish ?? true;
  const isClone = !!source;
  const initial = initialForm(source);
  const pythonVersions = initial.pythonVersions;
  const [repoUrl, setRepoUrl] = useState(initial.repoUrl);
  // check at once (after a paste, on blur), not after the typing pause
  const [urgent, setUrgent] = useState(false);
  // a field the user set is never overwritten by what's detected; a clone's
  // fields are the source's
  const [slug, setSlug] = useState("");
  const [slugEdited, setSlugEdited] = useState(isClone);
  const [branch, setBranch] = useState(initial.branch);
  const [branchEdited, setBranchEdited] = useState(isClone);
  const [appType, setAppType] = useState<AppType>(initial.appType);
  const [typeChosen, setTypeChosen] = useState(isClone);
  const [mainFile, setMainFile] = useState(initial.mainFile);
  const [mainFileEdited, setMainFileEdited] = useState(isClone);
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
  // the summary rows; null: as the dialog decides (Repository access opens
  // when the repository asks for a credential)
  const [secretsOpen, setSecretsOpen] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const [accessOpen, setAccessOpen] = useState<boolean | null>(null);
  const [tomlOpen, setTomlOpen] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  // -- the repository check
  const url = repoUrl.trim();
  const urlOk = isRepoUrl(url);
  // said once the user pauses (blur), not while they type
  const urlInvalid = url !== "" && !urlOk && urgent;
  let credentialId: string | null | undefined;
  if (access.mode === "existing") credentialId = access.id;
  else if (access.mode === "source") credentialId = source?.git_credential_id;
  const request = urlOk && open
    ? {
        repo_url: url,
        ...(branchEdited && branch.trim() ? { branch: branch.trim() } : {}),
        ...(credentialId ? { git_credential_id: credentialId } : {}),
      }
    : null;
  const inspection = useRepoInspection(request, urgent ? 0 : undefined);
  // the last result for this URL, kept while a newer check (another
  // credential, say) runs, so detected values don't flicker
  const [found, setFound] = useState<Found | null>(null);
  if (inspection.status === "done" && found?.result !== inspection.result)
    setFound({ repoUrl: url, result: inspection.result });
  const result = found?.repoUrl === url ? found.result : null;
  const detected = result?.reachable ? result.detected_type ?? null : null;
  const needsCredential = !!result && !result.reachable && result.needs_credential;

  // -- the values: the user's, else what the repository says, else defaults
  const effectiveSlug = slugEdited ? slug : slugFromRepo(url);
  const effectiveType: AppType = typeChosen ? appType : detected ?? appType;
  const candidate = detected === "streamlit" ? result?.main_file_candidates?.[0] : undefined;
  const effectiveMainFile = mainFileEdited ? mainFile : candidate ?? mainFile;
  const effectiveBranch = branchEdited ? branch : result?.default_branch ?? branch;

  const isStatic = effectiveType === "static";
  const isPython = effectiveType === "python";
  const template = templateFor(startCommand);
  const commandError = isPython ? startCommandError(startCommand) : "";
  const healthError = isPython ? healthPathError(healthPath) : "";
  const slugOk = SLUG_RE.test(effectiveSlug);
  const effectivePublic = isPublic && mayPublish;
  // persistent storage (issue #360): Streamlit and python apps, where the platform offers it
  const offersStorage = !isStatic && !!me?.storage_enabled;
  const storageSize = offersStorage ? storage.trim() : "";
  const storageError = storageSize && storageSizeError(storageSize, null, me?.storage_max_size ?? null);
  const accessComplete = choiceComplete(access, repoUrl);

  // why Deploy is disabled, first reason first ("" when it isn't)
  let blocker = "";
  if (!url) blocker = "Enter the repository URL";
  else if (!urlOk) blocker = "The repository URL isn't a remote git URL";
  else if (!effectiveSlug) blocker = "Enter a name";
  else if (!slugOk) blocker = "The name takes lowercase letters, digits and dashes only";
  else if (!accessComplete) blocker = "Finish the new credential under Repository access";
  else if (storageError) blocker = "Fix the storage size under Branch, tags & storage";
  else if (commandError) blocker = "Fix the start command";
  else if (healthError) blocker = "Fix the health check path";
  const canSubmit = !blocker && !busy;

  const texts = dialogTexts(source);
  // the source's secrets go with a clone unless the user opts out; a static site has none
  const clonesSecrets = !!texts.secretsSource && copySecrets && !isStatic;

  const sample = source ?? apps?.[0];
  const servedAt = appUrlFor(effectiveSlug || "<name>", sample);

  const chooseTemplate = (id: string) => {
    const chosen = PYTHON_TEMPLATES.find((t) => t.id === id) ?? PYTHON_TEMPLATES[0];
    // "custom" keeps what was typed, as a starting point
    if (chosen.command) setStartCommand(chosen.command);
    setHealthPath(chosen.healthPath);
  };

  let credentialName: string | null = null;
  if (access.mode === "existing")
    credentialName = credentials.find((c) => c.id === access.id)?.name ?? null;
  else if (access.mode === "new") credentialName = access.credential.name.trim() || null;

  const toml = orbitalToml({
    slug: effectiveSlug,
    repoUrl: url || "https://github.com/org/repo",
    branch: effectiveBranch.trim() || "main",
    appType: effectiveType,
    mainFile: effectiveMainFile.trim() || DEFAULT_MAIN_FILE,
    python,
    defaultPython: PYTHON_VERSIONS[0],
    buildCommand: buildCommand.trim(),
    outputDir: outputDir.trim() || ".",
    startCommand: startCommand.trim(),
    healthPath,
    isPublic: effectivePublic,
    groups,
    tags,
    storage: storageSize,
    credentialName,
  });

  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      const body = {
        slug: effectiveSlug,
        repo_url: url,
        branch: effectiveBranch.trim() || "main",
        app_type: effectiveType,
        ...typeFields(effectiveType, isClone, {
          buildCommand,
          outputDir,
          startCommand,
          healthPath,
          mainFile: effectiveMainFile,
          python,
        }),
        public: effectivePublic,
        allowed_groups: effectivePublic ? [] : groups,
        tags,
        secrets_toml: isStatic ? undefined : secrets.trim() || undefined,
        storage_size: storageSize || undefined,
      };
      // a new credential is created first; the app's creation tests its access
      const save = (id: string | null | undefined) =>
        source ? saveClone(source, body, id, clonesSecrets) : saveNew(body, id);
      const app = await withRepositoryAccess(access, repoUrl, me?.groups ?? [], save);
      onClose();
      router.push(`/apps/${app.id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  // Enter in a one-line text field submits a valid form; not in a picker
  // (Enter adds the typed chip there), a textarea or a select
  const onKeyDown = (e: KeyboardEvent) => {
    const target = e.target as HTMLElement;
    if (
      e.key !== "Enter" ||
      e.defaultPrevented ||
      !(target instanceof HTMLInputElement) ||
      target.type !== "text" ||
      target.getAttribute("aria-autocomplete")
    )
      return;
    e.preventDefault();
    if (canSubmit) void submit();
  };

  const pythonSelect = (
    <TextField
      label="Python"
      size="small"
      select
      sx={{ minWidth: 100, flexShrink: 0 }}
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

  const nameField = (
    <TextField
      label="Name"
      required
      size="small"
      fullWidth
      value={effectiveSlug}
      onChange={(e) => {
        setSlug(e.target.value.toLowerCase());
        setSlugEdited(true);
      }}
      error={effectiveSlug !== "" && !slugOk}
      helperText={effectiveSlug && !slugOk ? "lowercase letters, digits and dashes only" : undefined}
      // the URL preview describes it, unless the error does
      slotProps={{
        htmlInput: effectiveSlug && !slugOk ? {} : { "aria-describedby": "new-app-url-preview" },
      }}
    />
  );

  const row = { direction: { xs: "column", sm: "row" }, spacing: 2 } as const;

  // -- the summary rows' values
  const tagsText = tags.length ? plural(tags.length, "tag") : "no tags";
  let storageText = "";
  if (offersStorage) storageText = storageSize ? ` · ${storageSize} volume` : " · no volume";
  const moreSummary = `${effectiveBranch.trim() || "main"} · ${tagsText}${storageText}${
    storageError ? ` · ${storageError}` : ""
  }`;

  let accessSummary = "none: public repository";
  let accessTone: "attention" | undefined;
  if (access.mode === "existing") accessSummary = credentialName ?? "a credential";
  else if (access.mode === "source")
    accessSummary = `${source?.git_credential_name ?? "the source's credential"}, as ${source?.slug}`;
  else if (access.mode === "new") {
    accessSummary = `new credential ${credentialName ?? ""}`.trim();
    if (!accessComplete) {
      accessSummary += ", not finished";
      accessTone = "attention";
    }
  } else if (needsCredential) {
    accessSummary = "needed: the repository asks for a credential";
    accessTone = "attention";
  } else if (result?.reachable) accessSummary = "not needed: public repository";

  return (
    <Dialog
      open={open}
      onClose={onClose}
      maxWidth="md"
      fullWidth
      fullScreen={fullScreen}
      aria-describedby="new-app-intro"
    >
      <DialogTitle sx={{ pb: 0.5 }}>{texts.title}</DialogTitle>
      <DialogContent onKeyDown={onKeyDown}>
        <Typography id="new-app-intro" variant="body2" color="text.secondary" sx={{ mb: 2.5 }}>
          {texts.intro}
        </Typography>
        <Stack spacing={3}>
          {error && <Alert severity="error">{error}</Alert>}
          <Stack spacing={1}>
            <TextField
              label="Git repository URL"
              required
              fullWidth
              autoFocus={!isClone}
              placeholder="https://github.com/org/repo"
              value={repoUrl}
              onChange={(e) => {
                setRepoUrl(e.target.value);
                const input = (e.nativeEvent as InputEvent).inputType;
                setUrgent(input === "insertFromPaste" || input === "insertFromDrop");
              }}
              onBlur={() => setUrgent(true)}
              error={urlInvalid}
              helperText={
                urlInvalid
                  ? "a remote git URL: https://host/org/repo, or git@host:org/repo for SSH"
                  : undefined
              }
              slotProps={{
                htmlInput: urlInvalid ? {} : { "aria-describedby": "new-app-repo-check" },
              }}
            />
            <Box id="new-app-repo-check" role="status" aria-live="polite">
              <RepoCheck inspection={inspection} withCredential={!!credentialId} />
            </Box>
          </Stack>

          <ChoiceCards
            label="App type"
            value={effectiveType}
            columns={3}
            choices={TYPE_CHOICES.map((c) => ({
              ...c,
              badge: c.value === detected ? "detected" : undefined,
            }))}
            onChange={(v) => {
              setAppType(v);
              setTypeChosen(true);
            }}
          />

          <Stack spacing={1}>
            {effectiveType === "streamlit" && (
              <Stack {...row}>
                {nameField}
                <TextField
                  label="Main file"
                  size="small"
                  fullWidth
                  value={effectiveMainFile}
                  onChange={(e) => {
                    setMainFile(e.target.value);
                    setMainFileEdited(true);
                  }}
                  slotProps={{ htmlInput: { style: { fontFamily: mono } } }}
                />
                {pythonSelect}
              </Stack>
            )}
            {isPython && (
              <>
                <Stack {...row}>
                  {nameField}
                  <TextField
                    label="Framework"
                    size="small"
                    select
                    fullWidth
                    value={template.id}
                    onChange={(e) => chooseTemplate(e.target.value)}
                  >
                    {PYTHON_TEMPLATES.map((t) => (
                      <MenuItem key={t.id} value={t.id}>
                        {t.label}
                      </MenuItem>
                    ))}
                  </TextField>
                  {pythonSelect}
                </Stack>
                <Stack {...row} sx={{ pt: 1.5 }}>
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
                      `${template.hint}; run from the repository root, without a shell`
                    }
                    slotProps={{ input: { sx: { fontFamily: mono, fontSize: "0.85rem" } } }}
                    sx={{ flex: 2 }}
                  />
                  <TextField
                    label="Health check path"
                    size="small"
                    value={healthPath}
                    onChange={(e) => setHealthPath(e.target.value)}
                    error={!!healthError}
                    helperText={healthError || "must answer 200 once the app is ready"}
                    sx={{ flex: 1 }}
                  />
                </Stack>
              </>
            )}
            {isStatic && (
              <Stack {...row}>
                {nameField}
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
            <Typography id="new-app-url-preview" variant="body2" color="text.secondary">
              Will be served at{" "}
              <Box component="span" sx={{ fontFamily: mono, fontWeight: 600, color: "text.primary" }}>
                {servedAt ?? `${effectiveSlug || "<name>"}.<apps domain>`}
              </Box>
              {!slugEdited && effectiveSlug && " · name filled in from the repository"}
            </Typography>
          </Stack>

          <Stack spacing={1.5}>
            <ChoiceCards
              label="Who can open it"
              value={effectivePublic ? "public" : "groups"}
              columns={2}
              choices={[
                {
                  value: "public",
                  title: "Anyone with the link",
                  description: mayPublish
                    ? undefined
                    : "Public sharing is restricted to specific groups on this platform",
                  disabled: !mayPublish,
                },
                { value: "groups", title: "Only some groups" },
              ]}
              onChange={(v) => setIsPublic(v === "public")}
            />
            {!effectivePublic && (
              <GroupPicker
                value={groups}
                onChange={setGroups}
                label="Allowed groups"
                helperText="type to filter or add a group and press Enter — empty means any signed-in user"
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
          </Stack>

          <Box sx={{ borderTop: 1, borderColor: "divider" }}>
            {!isClone && !isStatic && (
              <SettingsRow
                title="Secrets"
                value={secretsSummary(secrets)}
                expanded={secretsOpen}
                onToggle={setSecretsOpen}
              >
                <TextField
                  label="Secrets (TOML)"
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
                      ? "TOML, in the file $ORBITAL_SECRETS_FILE names; never in orbital.toml"
                      : "TOML, exposed to the app via st.secrets; never in orbital.toml"
                  }
                />
              </SettingsRow>
            )}
            <SettingsRow
              title="Branch, tags & storage"
              value={moreSummary}
              tone={storageError ? "error" : undefined}
              expanded={moreOpen || !!storageError}
              onToggle={setMoreOpen}
            >
              <Stack spacing={2}>
                <TextField
                  label="Branch"
                  size="small"
                  value={effectiveBranch}
                  onChange={(e) => {
                    setBranch(e.target.value);
                    setBranchEdited(true);
                  }}
                  helperText={
                    !branchEdited && result?.default_branch
                      ? "the repository's default branch"
                      : "pushes to it redeploy the app"
                  }
                />
                <TagPicker
                  value={tags}
                  onChange={setTags}
                  helperText="type to search existing tags or add a new one and press Enter"
                />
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
              </Stack>
            </SettingsRow>
            <SettingsRow
              title="Repository access"
              value={accessSummary}
              tone={accessTone}
              expanded={accessOpen ?? (needsCredential || (access.mode === "new" && !accessComplete))}
              onToggle={setAccessOpen}
            >
              <Stack spacing={2}>
                {needsCredential && access.mode === "none" && (
                  <Alert severity="info" variant="outlined">
                    The repository asks for a credential: choose one that can read it, or create one
                    with <b>New credential…</b>
                  </Alert>
                )}
                <RepositoryAccess
                  repoUrl={repoUrl}
                  slug={effectiveSlug}
                  source={texts.credentialSource}
                  value={access}
                  onChange={setAccess}
                />
              </Stack>
            </SettingsRow>
          </Box>
          <TomlPreview open={tomlOpen} toml={toml} />
        </Stack>
      </DialogContent>
      <DialogActions
        sx={{ px: 3, pb: 2.5, pt: 1.5, flexWrap: "wrap", gap: 1, "& > :not(style) ~ :not(style)": { ml: 0 } }}
      >
        <Box sx={{ flex: "1 1 240px", minWidth: 0 }}>
          <TomlLink open={tomlOpen} onToggle={() => setTomlOpen((o) => !o)} />
        </Box>
        {blocker && !busy && (
          <Typography id="new-app-blocker" variant="body2" color="text.secondary">
            {blocker}
          </Typography>
        )}
        <Button onClick={onClose}>Cancel</Button>
        <Button
          variant="contained"
          loading={busy}
          disabled={!canSubmit}
          onClick={submit}
          aria-describedby={blocker ? "new-app-blocker" : undefined}
        >
          {texts.action(effectiveSlug)}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
