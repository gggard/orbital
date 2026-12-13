// The New app dialog's form logic, outside React (issue #406): its initial
// values, the values it derives, why Deploy is disabled, the summary rows'
// texts and what it sends to the API.
import type { KeyboardEvent } from "react";
import { orbitalToml, slugFromRepo } from "@/components/create-app/repo";
import { type RepoInspectOut, cloneApp, createApp } from "@/lib/api";
import type { RepositoryAccessChoice } from "@/lib/gitcred";
import { PYTHON_TEMPLATES, healthPathError, startCommandError } from "@/lib/pythonApps";
import { storageSizeError } from "@/lib/storage";
import type { AppCreate, AppOut, AppType, GitCredentialOut, Me } from "@/lib/types";

export const PYTHON_VERSIONS = ["3.12"];
export const DEFAULT_MAIN_FILE = "streamlit_app.py";

// The form's initial values: a new app's defaults, or a clone's source's settings.
export function initialForm(source?: AppOut) {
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

// What the dialog says, as a new app's or a clone's.
export function dialogTexts(source?: AppOut) {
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

export const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

// what the detection found that the form takes, for the repository URL it was for
export interface Found {
  repoUrl: string;
  result: RepoInspectOut;
}

// The credential the form chose, for the API: undefined if none, null if
// the source's has none.
export function credentialIdFor(
  access: RepositoryAccessChoice,
  source: AppOut | undefined,
): string | null | undefined {
  if (access.mode === "existing") return access.id;
  if (access.mode === "source") return source?.git_credential_id;
  return undefined;
}

// The chosen credential's name, for the summary and orbital.toml (null: none).
export function credentialNameFor(
  access: RepositoryAccessChoice,
  credentials: GitCredentialOut[],
): string | null {
  if (access.mode === "existing") return credentials.find((c) => c.id === access.id)?.name ?? null;
  if (access.mode === "new") return access.credential.name.trim() || null;
  return null;
}

// The inspection to run (null: none yet), with the branch the user set and
// the credential chosen.
export function inspectRequest(
  url: string,
  ready: boolean,
  branch: string,
  credentialId: string | null | undefined,
) {
  if (!ready) return null;
  return {
    repo_url: url,
    ...(branch ? { branch } : {}),
    ...(credentialId ? { git_credential_id: credentialId } : {}),
  };
}

// The fields a detection may fill in, and whether the user set them.
export interface DetectedFields {
  slug: string;
  slugEdited: boolean;
  appType: AppType;
  typeChosen: boolean;
  mainFile: string;
  mainFileEdited: boolean;
  branch: string;
  branchEdited: boolean;
}

// The values: the user's, else what the repository says, else defaults.
export function effectiveValues(f: DetectedFields, url: string, result: RepoInspectOut | null) {
  const detected = result?.reachable ? result.detected_type ?? null : null;
  const candidate = detected === "streamlit" ? result?.main_file_candidates?.[0] : undefined;
  return {
    detected,
    needsCredential: !!result && !result.reachable && result.needs_credential,
    slug: f.slugEdited ? f.slug : slugFromRepo(url),
    type: (f.typeChosen ? f.appType : detected ?? f.appType) as AppType,
    mainFile: f.mainFileEdited ? f.mainFile : candidate ?? f.mainFile,
    branch: f.branchEdited ? f.branch : result?.default_branch ?? f.branch,
  };
}

// The checks on the type's fields and the storage size.
export function fieldChecks(
  appType: AppType,
  f: { startCommand: string; healthPath: string; storage: string },
  me: Me | undefined,
) {
  const isPython = appType === "python";
  // persistent storage (issue #360): Streamlit and python apps, where the platform offers it
  const offersStorage = appType !== "static" && !!me?.storage_enabled;
  const storageSize = offersStorage ? f.storage.trim() : "";
  return {
    commandError: isPython ? startCommandError(f.startCommand) : "",
    healthError: isPython ? healthPathError(f.healthPath) : "",
    offersStorage,
    storageSize,
    storageError: storageSize && storageSizeError(storageSize, null, me?.storage_max_size ?? null),
  };
}

// Why Deploy is disabled, first reason first ("" when it isn't).
export function blockerFor(c: {
  url: string;
  urlOk: boolean;
  slug: string;
  slugOk: boolean;
  accessComplete: boolean;
  storageError: string;
  commandError: string;
  healthError: string;
}): string {
  if (!c.url) return "Enter the repository URL";
  if (!c.urlOk) return "The repository URL isn't a remote git URL";
  if (!c.slug) return "Enter a name";
  if (!c.slugOk) return "The name takes lowercase letters, digits and dashes only";
  if (!c.accessComplete) return "Finish the new credential under Repository access";
  if (c.storageError) return "Fix the storage size under Branch, tags & storage";
  if (c.commandError) return "Fix the start command";
  if (c.healthError) return "Fix the health check path";
  return "";
}

// The "Branch, tags & storage" row's value.
export function moreSummary(
  branch: string,
  tags: string[],
  storage: { offersStorage: boolean; storageSize: string; storageError: string },
): string {
  const parts = [branch.trim() || "main", tags.length ? plural(tags.length, "tag") : "no tags"];
  if (storage.offersStorage) parts.push(storage.storageSize ? `${storage.storageSize} volume` : "no volume");
  if (storage.storageError) parts.push(storage.storageError);
  return parts.join(" · ");
}

// The "Repository access" row's value, and whether it asks for attention.
export function accessSummaryFor(a: {
  access: RepositoryAccessChoice;
  credentialName: string | null;
  source: AppOut | undefined;
  accessComplete: boolean;
  needsCredential: boolean;
  reachable: boolean;
}): { summary: string; tone?: "attention" } {
  if (a.access.mode === "existing") return { summary: a.credentialName ?? "a credential" };
  if (a.access.mode === "source")
    return {
      summary: `${a.source?.git_credential_name ?? "the source's credential"}, as ${a.source?.slug}`,
    };
  if (a.access.mode === "new") {
    const summary = `new credential ${a.credentialName ?? ""}`.trim();
    return a.accessComplete ? { summary } : { summary: `${summary}, not finished`, tone: "attention" };
  }
  if (a.needsCredential)
    return { summary: "needed: the repository asks for a credential", tone: "attention" };
  return { summary: a.reachable ? "not needed: public repository" : "none: public repository" };
}

// The fields of the form the API and orbital.toml take, as entered.
export interface AppFields {
  slug: string;
  url: string;
  branch: string;
  appType: AppType;
  mainFile: string;
  python: string;
  buildCommand: string;
  outputDir: string;
  startCommand: string;
  healthPath: string;
  isPublic: boolean;
  groups: string[];
  tags: string[];
  storageSize: string;
}

// The orbital.toml the form amounts to.
export function formToml(f: AppFields, credentialName: string | null): string {
  return orbitalToml({
    slug: f.slug,
    repoUrl: f.url || "https://github.com/org/repo",
    branch: f.branch.trim() || "main",
    appType: f.appType,
    mainFile: f.mainFile.trim() || DEFAULT_MAIN_FILE,
    python: f.python,
    defaultPython: PYTHON_VERSIONS[0],
    buildCommand: f.buildCommand.trim(),
    outputDir: f.outputDir.trim() || ".",
    startCommand: f.startCommand.trim(),
    healthPath: f.healthPath,
    isPublic: f.isPublic,
    groups: f.groups,
    tags: f.tags,
    storage: f.storageSize,
    credentialName,
  });
}

// The type-specific fields of the form, for the API.
function typeFields(appType: AppType, isClone: boolean, f: AppFields) {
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

// The app the form describes, for the API.
function appBody(f: AppFields, isClone: boolean, secrets: string) {
  return {
    slug: f.slug,
    repo_url: f.url,
    branch: f.branch.trim() || "main",
    app_type: f.appType,
    ...typeFields(f.appType, isClone, f),
    public: f.isPublic,
    allowed_groups: f.isPublic ? [] : f.groups,
    tags: f.tags,
    secrets_toml: f.appType === "static" ? undefined : secrets.trim() || undefined,
    storage_size: f.storageSize || undefined,
  };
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

const errorMessage = (e: unknown) => (e instanceof Error ? e.message : String(e));

// Saves the app (a new one, or a clone of `source`), a new credential first:
// the app's creation tests its access.
export async function deployApp(d: {
  fields: AppFields;
  secrets: string;
  source: AppOut | undefined;
  clonesSecrets: boolean;
  withAccess: (save: (id: string | null | undefined) => Promise<AppOut>) => Promise<AppOut>;
  setBusy: (busy: boolean) => void;
  setError: (error: string) => void;
  onDone: (app: AppOut) => void;
}) {
  d.setBusy(true);
  d.setError("");
  try {
    const body = appBody(d.fields, !!d.source, d.secrets);
    const { source } = d;
    const save = source
      ? (id: string | null | undefined) => saveClone(source, body, id, d.clonesSecrets)
      : (id: string | null | undefined) => saveNew(body, id);
    d.onDone(await d.withAccess(save));
  } catch (e) {
    d.setError(errorMessage(e));
  } finally {
    d.setBusy(false);
  }
}

// Enter in a one-line text field submits a valid form; not in a picker
// (Enter adds the typed chip there), a textarea or a select.
export function isSubmitKey(e: KeyboardEvent): boolean {
  const target = e.target as HTMLElement;
  return (
    e.key === "Enter" &&
    !e.defaultPrevented &&
    target instanceof HTMLInputElement &&
    target.type === "text" &&
    !target.getAttribute("aria-autocomplete")
  );
}
