// Repository access (private git repositories, issue #356): which credentials
// fit a repository, and the "Repository access" choice of the New app dialog
// and the Settings tab. The server checks all of this again; here it only
// keeps the console's choices to the ones that can work.
import { createGitCredential, deleteGitCredential } from "./api";
import type { GitCredentialKind, GitCredentialOut, Me } from "./types";

export type Transport = "https" | "http" | "ssh";

// (transport, host) of a repository URL, host lowercase without port — the
// console's copy of orbital.gitcred.repo_location
export function repoLocation(url: string): { transport: Transport; host: string } | null {
  const trimmed = url.trim();
  const scheme = /^([a-z][a-z0-9+.-]*):\/\/(?:[^@/]*@)?([^/:]+)/i.exec(trimmed);
  if (scheme) {
    const transport = scheme[1].toLowerCase();
    if (transport === "https" || transport === "http" || transport === "ssh") {
      return { transport, host: scheme[2].toLowerCase() };
    }
    return null;
  }
  const scp = /^[^@/:]+@([^/:]+):/.exec(trimmed);
  return scp ? { transport: "ssh", host: scp[1].toLowerCase() } : null;
}

// the credential kind a repository URL takes: tokens over HTTPS only (never
// in clear text over http://), deploy keys over SSH
export function kindFor(url: string): GitCredentialKind | null {
  const location = repoLocation(url);
  if (location?.transport === "https") return "https_token";
  if (location?.transport === "ssh") return "ssh_key";
  return null;
}

// the listed credentials an app (appSlug, or a new one) could use for this
// repository: its host and transport, and an app's own credential only if
// it's unattached or already this app's
export function usableCredentials(
  credentials: GitCredentialOut[],
  repoUrl: string,
  appSlug?: string,
): GitCredentialOut[] {
  const location = repoLocation(repoUrl);
  const kind = kindFor(repoUrl);
  if (!location || !kind) return [];
  return credentials.filter(
    (c) =>
      c.host === location.host &&
      c.kind === kind &&
      (c.scope !== "app" || c.apps.length === 0 || (appSlug !== undefined && c.apps.includes(appSlug))),
  );
}

// a name for an app's new credential that no listed one has
export function newCredentialName(slug: string, credentials: GitCredentialOut[]): string {
  const taken = new Set(credentials.map((c) => c.name));
  const base = slug || "git";
  if (!taken.has(base)) return base;
  for (let i = 2; ; i++) {
    if (!taken.has(`${base}-${i}`)) return `${base}-${i}`;
  }
}

// a new credential's kind is the repository URL's (kindFor)
export interface NewCredential {
  name: string;
  username: string;
  token: string;
  privateKey: string;
  knownHosts: string;
  // share with the caller's groups instead of keeping it to this app
  share: boolean;
}

export type RepositoryAccessChoice =
  | { mode: "none" }
  // a clone (issue #385): the source app's credential, left to the server,
  // which reuses a shared one and copies an app's own
  | { mode: "source" }
  | { mode: "existing"; id: string }
  | { mode: "new"; credential: NewCredential };

export const emptyNewCredential = (name: string): NewCredential => ({
  name,
  username: "",
  token: "",
  privateKey: "",
  knownHosts: "",
  share: false,
});

export function choiceFor(credentialId: string | null | undefined): RepositoryAccessChoice {
  return credentialId ? { mode: "existing", id: credentialId } : { mode: "none" };
}

// whether the choice can be submitted as is, for this repository
export function choiceComplete(choice: RepositoryAccessChoice, repoUrl: string): boolean {
  if (choice.mode === "none" || choice.mode === "source") return true;
  if (choice.mode === "existing") return choice.id !== "";
  const c = choice.credential;
  const kind = kindFor(repoUrl);
  if (c.name.trim() === "" || kind === null) return false;
  return kind === "https_token"
    ? c.token.trim() !== ""
    : c.privateKey.trim() !== "" && c.knownHosts.trim() !== "";
}

// Runs `save` with the credential id the choice stands for (null: none;
// undefined: the source app's, for a clone),
// creating the new credential first if the choice is one. If `save` fails,
// the credential just created is deleted again, so a retry starts clean.
export async function withRepositoryAccess<T>(
  choice: RepositoryAccessChoice,
  repoUrl: string,
  groups: string[],
  save: (credentialId: string | null | undefined) => Promise<T>,
): Promise<T> {
  if (choice.mode === "source") return save(undefined);
  if (choice.mode === "none") return save(null);
  if (choice.mode === "existing") return save(choice.id);
  const c = choice.credential;
  const host = repoLocation(repoUrl)?.host ?? "";
  const kind = kindFor(repoUrl) ?? "https_token";
  const created = await createGitCredential({
    name: c.name.trim(),
    kind,
    host,
    ...(c.share ? { scope: "group", owner_groups: groups } : { scope: "app" }),
    ...(kind === "https_token"
      ? { token: c.token.trim(), ...(c.username.trim() && { username: c.username.trim() }) }
      : { private_key: c.privateKey, known_hosts: c.knownHosts }),
  });
  try {
    return await save(created.id);
  } catch (e) {
    await deleteGitCredential(created.id).catch(() => undefined);
    throw e;
  }
}

export const KIND_LABELS: Record<GitCredentialKind, string> = {
  https_token: "HTTPS token",
  ssh_key: "SSH deploy key",
};

export function credentialLabel(c: GitCredentialOut): string {
  let scope = "platform-wide";
  if (c.scope === "group") scope = `groups: ${c.owner_groups.join(", ")}`;
  else if (c.scope === "app") scope = c.apps.length ? "this app's" : "yours, for one app";
  return `${c.name} — ${KIND_LABELS[c.kind]} · ${scope}`;
}

// who may use a credential, in words
export function scopeSummary(c: GitCredentialOut): string {
  if (c.scope === "platform") return "Every app (platform-wide)";
  if (c.scope === "group") return `Apps of ${c.owner_groups.join(", ")}`;
  return c.apps.length ? "One app" : "One app (not attached yet)";
}

// Whether `me` may delete it — the console's copy of
// orbital.api.security.can_manage_credential, to hide a button that would
// only answer 403 (the API decides). Viewers never; platform-wide ones:
// admins; a group's: creators of one of its groups; an app's: the creators
// who can see it (of its app, or its creator while it's unattached).
export function mayDeleteCredential(me: Me | undefined, c: GitCredentialOut): boolean {
  if (!me) return false;
  if (me.role === "admin") return true;
  if (me.role !== "creator" || c.scope === "platform") return false;
  if (c.scope === "group") return c.owner_groups.some((g) => me.groups.includes(g));
  return true;
}
