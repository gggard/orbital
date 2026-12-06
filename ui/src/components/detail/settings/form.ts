// The Settings tab's form (issue #405): one set of values for every section,
// what changed against the app, and the one PATCH that saves the changes.
// Pure functions, tested on their own (form.test.ts).
import { type RepositoryAccessChoice, choiceComplete, choiceFor, repoLocation } from "@/lib/gitcred";
import { healthPathError, startCommandError } from "@/lib/pythonApps";
import { storageChanged, storageSizeError } from "@/lib/storage";
import type { AppOut, AppType, Me } from "@/lib/types";

export const PYTHON_VERSIONS = ["3.12"];

// trims to at most 1 decimal, e.g. 10 -> "10", 0.5 -> "0.5"
export const fmt = (n: number) => (Number.isInteger(n) ? String(n) : n.toFixed(1));

export interface SettingsValues {
  repoUrl: string;
  branch: string;
  mainFile: string;
  python: string;
  buildCommand: string;
  outputDir: string;
  startCommand: string;
  healthPath: string;
  access: RepositoryAccessChoice;
  pollEnabled: boolean;
  pollMinutes: string;
  hibernateEnabled: boolean;
  hibernateHours: string;
  storageSize: string;
  tags: string[];
}

export type FieldKey = keyof SettingsValues;

export type SectionId = "source" | "deploys" | "runtime" | "tags" | "danger";

export const SECTIONS: readonly { id: SectionId; title: string }[] = [
  { id: "source", title: "Source" },
  { id: "deploys", title: "Automatic deploys" },
  { id: "runtime", title: "Runtime & storage" },
  { id: "tags", title: "Tags" },
  { id: "danger", title: "Danger zone" },
];

export const sectionTitle = (id: SectionId) => SECTIONS.find((s) => s.id === id)!.title;

/** What saving a changed field does to the app: rebuild it (a new image),
 *  restart it (the same image, a new Deployment), or nothing (applies live). */
export type Effect = "rebuild" | "restart" | "live";

interface FieldMeta {
  label: string;
  section: SectionId;
  effect: Effect;
  // the API field (schemas.AppUpdate) limited to some app types (TYPE_FIELDS)
  types?: readonly AppType[];
}

// In display order. Rebuilds: api/apps.py, _apply_rebuild_fields (branch and
// _REBUILD_FIELDS) and _apply_repo_url; restarts: health_path and storage_size.
export const FIELDS: Record<FieldKey, FieldMeta> = {
  repoUrl: { label: "Repository", section: "source", effect: "rebuild" },
  branch: { label: "Branch", section: "source", effect: "rebuild" },
  mainFile: { label: "Main file", section: "source", effect: "rebuild", types: ["streamlit"] },
  python: { label: "Python", section: "source", effect: "rebuild", types: ["streamlit", "python"] },
  buildCommand: { label: "Build command", section: "source", effect: "rebuild", types: ["static"] },
  outputDir: { label: "Output directory", section: "source", effect: "rebuild", types: ["static"] },
  startCommand: { label: "Start command", section: "source", effect: "rebuild", types: ["python"] },
  healthPath: { label: "Health check path", section: "source", effect: "restart", types: ["python"] },
  access: { label: "Repository access", section: "source", effect: "live" },
  pollEnabled: { label: "Deploy on", section: "deploys", effect: "live" },
  pollMinutes: { label: "Poll interval", section: "deploys", effect: "live" },
  hibernateEnabled: { label: "Sleep when idle", section: "runtime", effect: "live" },
  hibernateHours: { label: "Idle timeout", section: "runtime", effect: "live" },
  storageSize: {
    label: "Persistent storage",
    section: "runtime",
    effect: "restart",
    types: ["streamlit", "python"],
  },
  tags: { label: "Tags", section: "tags", effect: "live" },
};

const FIELD_KEYS = Object.keys(FIELDS) as FieldKey[];

/** Whether the field applies to this app's type (the console's TYPE_FIELDS). */
export function applies(app: AppOut, key: FieldKey): boolean {
  const types = FIELDS[key].types;
  return !types || types.includes(app.app_type);
}

/** The form's values for the app as it is. */
export function valuesFor(app: AppOut): SettingsValues {
  return {
    repoUrl: app.repo_url,
    branch: app.branch,
    mainFile: app.main_file ?? "",
    python: app.python_version ?? PYTHON_VERSIONS[0],
    buildCommand: app.build_command ?? "",
    outputDir: app.output_dir,
    startCommand: app.start_command ?? "",
    healthPath: app.health_path ?? "/",
    access: choiceFor(app.git_credential_id),
    pollEnabled: app.poll_enabled,
    pollMinutes: app.poll_interval_seconds ? String(app.poll_interval_seconds / 60) : "",
    hibernateEnabled: app.hibernate_enabled,
    hibernateHours: app.hibernate_after_seconds ? String(app.hibernate_after_seconds / 3600) : "",
    storageSize: app.storage_size ?? "",
    tags: app.tags,
  };
}

/** Whether the Source section names another repository (issue #384). */
export function repoChanged(app: AppOut, v: SettingsValues): boolean {
  return v.repoUrl.trim() !== app.repo_url;
}

/** The repository the access is checked against: the new one, once it's a URL. */
export function accessRepoUrl(app: AppOut, v: SettingsValues): string {
  return repoChanged(app, v) && !repoUrlError(v.repoUrl) ? v.repoUrl.trim() : app.repo_url;
}

export function accessChanged(app: AppOut, access: RepositoryAccessChoice): boolean {
  if (access.mode === "new") return true;
  return (access.mode === "existing" ? access.id : null) !== app.git_credential_id;
}

/** Whether one field differs from the app (a blank interval keeps the app's). */
export function fieldChanged(app: AppOut, key: FieldKey, v: SettingsValues): boolean {
  if (!applies(app, key)) return false;
  const base = valuesFor(app);
  switch (key) {
    case "repoUrl":
      return repoChanged(app, v);
    case "startCommand":
      return v.startCommand.trim() !== base.startCommand;
    case "access":
      return accessChanged(app, v.access);
    case "pollMinutes":
      return v.pollEnabled && v.pollMinutes !== "" && Number(v.pollMinutes) * 60 !== app.poll_interval_seconds;
    case "hibernateHours":
      return (
        v.hibernateEnabled &&
        v.hibernateHours !== "" &&
        Number(v.hibernateHours) * 3600 !== app.hibernate_after_seconds
      );
    case "storageSize":
      return storageChanged(app, v.storageSize);
    case "tags":
      return JSON.stringify(v.tags) !== JSON.stringify(app.tags);
    default:
      return v[key] !== base[key];
  }
}

/** The changed fields, in display order. */
export function changedFields(app: AppOut, v: SettingsValues): FieldKey[] {
  return FIELD_KEYS.filter((k) => fieldChanged(app, k, v));
}

/** What saving these changes does to the app, the strongest effect first. */
export function saveEffect(changed: readonly FieldKey[]): Effect {
  if (changed.some((k) => FIELDS[k].effect === "rebuild")) return "rebuild";
  if (changed.some((k) => FIELDS[k].effect === "restart")) return "restart";
  return "live";
}

/** An error for the repository URL field, or "" (the server checks it again). */
export function repoUrlError(url: string): string {
  if (!url.trim()) return "enter the repository URL";
  return repoLocation(url) ? "" : "a remote git URL: https://host/path, ssh://host/path or user@host:path";
}

/** The platform's limits, in the units the form uses (null until `me` loads). */
export function limits(me: Me | undefined) {
  return {
    pollDefaultMinutes: me ? me.git_poll_default_interval_seconds / 60 : null,
    pollMinMinutes: me ? me.git_poll_min_interval_seconds / 60 : null,
    hibernateDefaultHours: me ? me.hibernation_timeout_seconds / 3600 : null,
    hibernateMaxHours: me ? me.hibernation_max_timeout_seconds / 3600 : null,
    storageMax: me?.storage_max_size ?? null,
  };
}

export type FieldErrors = Partial<Record<FieldKey, string>>;

/** What the console can tell is wrong before saving, for the changed fields
 *  only (what isn't sent can't be refused). */
export function clientErrors(app: AppOut, v: SettingsValues, me: Me | undefined): FieldErrors {
  const errors: FieldErrors = {};
  const l = limits(me);
  for (const key of changedFields(app, v)) {
    let error = "";
    if (key === "repoUrl") error = repoUrlError(v.repoUrl);
    else if (key === "startCommand") error = startCommandError(v.startCommand);
    else if (key === "healthPath") error = healthPathError(v.healthPath);
    else if (key === "pollMinutes" && l.pollMinMinutes !== null && Number(v.pollMinutes) < l.pollMinMinutes)
      error = `must be at least ${fmt(l.pollMinMinutes)} min (platform minimum)`;
    else if (
      key === "hibernateHours" &&
      l.hibernateMaxHours !== null &&
      Number(v.hibernateHours) > l.hibernateMaxHours
    )
      error = `must be at most ${fmt(l.hibernateMaxHours)}h (platform maximum)`;
    else if (key === "storageSize") error = storageSizeError(v.storageSize, app.storage_size, l.storageMax);
    else if (key === "access" && !choiceComplete(v.access, accessRepoUrl(app, v)))
      error = "complete the new credential";
    if (error) errors[key] = error;
  }
  return errors;
}

/** The PATCH body for the changed fields, but the repository access, which
 *  withRepositoryAccess adds (it may create a credential first). */
export function patchBody(app: AppOut, v: SettingsValues, changed: readonly FieldKey[]) {
  const body: Record<string, unknown> = {};
  const has = (k: FieldKey) => changed.includes(k);
  if (has("repoUrl")) body.repo_url = v.repoUrl.trim();
  if (has("branch")) body.branch = v.branch;
  if (has("mainFile")) body.main_file = v.mainFile;
  if (has("python")) body.python_version = v.python;
  // "" clears it (no build step)
  if (has("buildCommand")) body.build_command = v.buildCommand;
  if (has("outputDir")) body.output_dir = v.outputDir;
  if (has("startCommand")) body.start_command = v.startCommand.trim();
  if (has("healthPath")) body.health_path = v.healthPath;
  if (has("pollEnabled")) body.poll_enabled = v.pollEnabled;
  if (has("pollMinutes")) body.poll_interval_seconds = Math.round(Number(v.pollMinutes) * 60);
  if (has("hibernateEnabled")) body.hibernate_enabled = v.hibernateEnabled;
  if (has("hibernateHours")) body.hibernate_after_seconds = Math.round(Number(v.hibernateHours) * 3600);
  if (has("storageSize")) body.storage_size = v.storageSize.trim();
  if (has("tags")) body.tags = v.tags;
  return body;
}

// API field names (and words of the API's messages) -> the form's fields
const API_FIELDS: [RegExp, FieldKey][] = [
  [/\brepo_url\b/, "repoUrl"],
  [/\bgit[ _]credential|repository access/i, "access"],
  [/\bmain_file\b/, "mainFile"],
  [/\bpython[ _]version/i, "python"],
  [/\bbuild_command\b/, "buildCommand"],
  [/\boutput_dir\b/, "outputDir"],
  [/\bstart_command\b/, "startCommand"],
  [/\bhealth_path\b/, "healthPath"],
  [/\bpoll_interval_seconds\b/, "pollMinutes"],
  [/\bhibernate_after_seconds\b/, "hibernateHours"],
  [/\bstorage_size\b|persistent storage/i, "storageSize"],
  [/\btags?\b/, "tags"],
  [/\bbranch\b/i, "branch"],
];

/** Which field an API error is about, if it names one: FastAPI's validation
 *  errors (detail: [{loc: ["body", field], msg}], as ApiError stringifies
 *  them) or the API's own 422 messages, which name the field. */
/** The field a FastAPI error's `loc` ends with: a name or a list index. */
function locField(last: unknown): string {
  return typeof last === "string" || typeof last === "number" ? String(last) : "";
}

export function errorFields(message: string, changed: readonly FieldKey[]): FieldErrors | null {
  let items: { field: string; msg: string }[] = [];
  try {
    const detail: unknown = JSON.parse(message);
    if (Array.isArray(detail)) {
      items = detail.map((d: { loc?: unknown[]; msg?: string }) => ({
        field: locField(d.loc?.at(-1)),
        msg: String(d.msg ?? message).replace(/^Value error, /, ""),
      }));
    }
  } catch {
    items = [{ field: message, msg: message }];
  }
  // a new repository checks the credential kept for it too (_recheck_credential)
  const eligible: readonly FieldKey[] = changed.includes("repoUrl") ? [...changed, "access"] : changed;
  const errors: FieldErrors = {};
  for (const { field, msg } of items) {
    const key = API_FIELDS.find(([re, k]) => eligible.includes(k) && re.test(field))?.[1];
    if (!key) return null; // one we can't place: the bar shows it whole
    errors[key] = msg;
  }
  return Object.keys(errors).length ? errors : null;
}

/** The snackbar message once saved. */
export function savedMessage(effect: Effect, saved: AppOut | undefined): string {
  if (effect === "rebuild") return "settings saved — rebuild scheduled";
  if (effect === "restart")
    return saved && !saved.restart_pending && saved.state === "sleeping"
      ? "settings saved — the app gets them when it next starts"
      : "settings saved — restart scheduled";
  return "settings saved";
}

// Shared helper text for the poll-interval and hibernate-timeout fields: an
// error message when the value is out of range, otherwise the platform
// default/limit (or a generic hint if neither is known yet).
export function intervalHelperText(outOfRange: string | false | undefined, hints: (string | false)[]): string {
  if (outOfRange) return outOfRange;
  return hints.filter(Boolean).join(" · ") || "leave blank to use the platform default";
}
