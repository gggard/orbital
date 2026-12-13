// The New app dialog's pure helpers (issue #406): the API's checks on a
// repository URL and a slug, the name a repository suggests, what an
// inspection found in words, the app's URL, and the equivalent orbital.toml.
import type { RepoInspectOut } from "@/lib/api";
import type { AppType } from "@/lib/types";

// orbital.schemas.REPO_URL_RE and MAX_REPO_URL_LENGTH: remote git URLs only
const HOST = "[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?";
const USER = "[A-Za-z0-9_][A-Za-z0-9_.+-]*";
const REPO_URL_RE = new RegExp(
  String.raw`^(?:(?:https?|ssh)://(?:${USER}(?::[^@/\s]*)?@)?${HOST}(?::[0-9]{1,5})?/` +
    String.raw`|${USER}@${HOST}:(?!-))[^\s]+$`,
);
const MAX_REPO_URL_LENGTH = 2048;

/** Whether the API would take this (trimmed) repository URL. */
export function isRepoUrl(url: string): boolean {
  return url.length <= MAX_REPO_URL_LENGTH && REPO_URL_RE.test(url);
}

// orbital.schemas.SLUG_RE: DNS-safe, at most 63 characters
export const SLUG_RE = /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$/;
const MAX_SLUG_LENGTH = 63;

/** The slug a repository's name suggests ("" if none): its last path
 * segment without .git, lowercase, other characters as single dashes;
 * none until the URL is a whole repository URL. */
/** `s` without `ch` at its end (a loop, not a regex: no backtracking). */
export function trimEnd(s: string, ch: string): string {
  let end = s.length;
  while (end > 0 && s[end - 1] === ch) end--;
  return s.slice(0, end);
}

/** `s` without `ch` at either end. */
const trimBoth = (s: string, ch: string): string => {
  let start = 0;
  while (start < s.length && s[start] === ch) start++;
  return trimEnd(s.slice(start), ch);
};

export function slugFromRepo(url: string): string {
  // a half-typed URL ("https://github.com/") would name the app after its host
  if (!isRepoUrl(url.trim())) return "";
  const last = trimEnd(url.trim(), "/").split(/[/:]/).pop() ?? "";
  const words = trimBoth(
    last
      .replace(/\.git$/i, "")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-"),
    "-",
  );
  const slug = trimEnd(words.slice(0, MAX_SLUG_LENGTH), "-");
  return SLUG_RE.test(slug) ? slug : "";
}

/** The files of a reachable repository worth naming: the main file and
 * the dependency file (a static site: what was found); empty if none. */
export function foundFiles(result: RepoInspectOut): string[] {
  if (result.detected_type === "static") return (result.files_found ?? []).slice(0, 3);
  const files = [result.main_file_candidates?.[0], result.dependency_file].filter(
    (f): f is string => !!f,
  );
  return files.length ? files : (result.files_found ?? []).slice(0, 3);
}

/** Why an inspection couldn't read the repository, in plain words. */
export function inspectionProblem(result: RepoInspectOut, withCredential: boolean): string {
  switch (result.error_code) {
    case "auth":
      return withCredential
        ? "The credential was refused, or can't read this repository."
        : "This repository is private (or doesn't exist): choose a credential under Repository access.";
    case "not_found":
      return withCredential
        ? "Repository not found, or the credential can't read it. Check the URL."
        : "Repository not found. Check the URL; a private repository needs a credential.";
    case "host":
      return "The git host can't be reached. Check the host name in the URL.";
    case "tls":
      return "The git host's TLS certificate isn't trusted by this platform.";
    case "host_key":
      return "The git host's SSH key doesn't match the credential's known hosts.";
    case "timeout":
      return "The git host didn't answer in time.";
    case "branch":
      return `That branch isn't in the repository${
        result.default_branch ? ` (its default branch is ${result.default_branch})` : ""
      }.`;
    case "empty":
      return "The repository is empty: push a first commit, then deploy.";
    default:
      return result.error || "The repository couldn't be read.";
  }
}

/** The app's URL for `slug`, from any listed app's URL (the API gives no
 * apps domain), without the scheme; null if no app shows how URLs look. */
export function appUrlFor(
  slug: string,
  sample: { slug: string; url: string } | undefined,
): string | null {
  if (!sample) return null;
  const url = sample.url.replace(/^[a-z]+:\/\//i, "");
  // host routing: <slug>.<apps domain>[:port]
  if (url.startsWith(`${sample.slug}.`)) return `${slug}${url.slice(sample.slug.length)}`;
  // path routing: <apps domain>[:port]/.../<slug>/
  const tail = `/${sample.slug}/`;
  if (url.endsWith(tail)) return `${url.slice(0, -tail.length)}/${slug}/`;
  return null;
}

/** "no secrets yet", "1 key"... from a TOML text, roughly (keys at any level). */
export function secretsSummary(toml: string): string {
  const keys = toml
    .split("\n")
    .filter((l) => /^\s*("[^"]*"|[A-Za-z0-9_.-]+)\s*=/.test(l)).length;
  if (keys) return `secrets.toml, ${keys} ${keys === 1 ? "key" : "keys"}`;
  return toml.trim() ? "secrets.toml" : "secrets.toml, none yet";
}

export interface ManifestFields {
  slug: string;
  repoUrl: string;
  branch: string;
  appType: AppType;
  mainFile: string;
  python: string;
  defaultPython: string;
  buildCommand: string;
  outputDir: string;
  startCommand: string;
  healthPath: string;
  isPublic: boolean;
  groups: string[];
  tags: string[];
  storage: string;
  credentialName: string | null;
}

// a TOML basic string: JSON's escapes are TOML's
const str = (v: string) => JSON.stringify(v);
const list = (v: string[]) => `[${v.map(str).join(", ")}]`;

type AddKey = (key: string, value: string | false) => void;

// the keys that apply to some app types only (TYPE_KEYS in manifest.py)
function addTypeKeys(f: ManifestFields, add: AddKey) {
  if (f.appType === "streamlit")
    add("main_file", f.mainFile !== "streamlit_app.py" && str(f.mainFile));
  if (f.appType !== "static") add("python_version", f.python !== f.defaultPython && str(f.python));
  if (f.appType === "static") {
    add("build_command", f.buildCommand !== "" && str(f.buildCommand));
    add("output_dir", f.outputDir !== "." && str(f.outputDir));
  }
  if (f.appType === "python") {
    add("start_command", str(f.startCommand));
    add("health_path", f.healthPath !== "/" && str(f.healthPath));
  }
}

/** The orbital.toml that `orbital apply` would make this app from: the
 * keys of cli/src/orbital_cli/manifest.py whose values aren't the API's
 * defaults; secrets never (a manifest is committed). */
export function orbitalToml(f: ManifestFields): string {
  const lines: string[] = [`slug = ${str(f.slug || "my-app")}`, `repo_url = ${str(f.repoUrl)}`];
  const add: AddKey = (key, value) => {
    if (value !== false) lines.push(`${key} = ${value}`);
  };
  add("branch", f.branch !== "main" && str(f.branch));
  add("app_type", f.appType !== "streamlit" && str(f.appType));
  addTypeKeys(f, add);
  add("public", !f.isPublic && "false");
  add("allowed_groups", !f.isPublic && f.groups.length > 0 && list(f.groups));
  add("tags", f.tags.length > 0 && list(f.tags));
  add("git_credential", !!f.credentialName && str(f.credentialName));
  add("storage_size", f.appType !== "static" && f.storage !== "" && str(f.storage));
  return lines.join("\n") + "\n";
}
