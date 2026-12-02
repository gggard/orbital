"use client";

import Alert from "@mui/material/Alert";
import FormControlLabel from "@mui/material/FormControlLabel";
import MenuItem from "@mui/material/MenuItem";
import Stack from "@mui/material/Stack";
import Switch from "@mui/material/Switch";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useGitCredentials, useMe } from "@/lib/api";
import {
  KIND_LABELS,
  type RepositoryAccessChoice,
  credentialLabel,
  emptyNewCredential,
  kindFor,
  newCredentialName,
  repoLocation,
  usableCredentials,
} from "@/lib/gitcred";
import type { GitCredentialKind } from "@/lib/types";
import { mono } from "@/theme";

const NONE = "__none__";
const NEW = "__new__";

// "Repository access" (issue #356): none (a public repository), one of the
// credentials that fit the repository, or a new one. The secret fields are
// write-only: the API never sends a credential's secret back.
export default function RepositoryAccess({
  repoUrl,
  slug,
  appSlug,
  value,
  onChange,
}: Readonly<{
  repoUrl: string;
  // for a new credential's default name
  slug: string;
  // the app being edited (its own credential stays selectable); none when creating
  appSlug?: string;
  value: RepositoryAccessChoice;
  onChange: (choice: RepositoryAccessChoice) => void;
}>) {
  const { data: credentials = [] } = useGitCredentials();
  const { data: me } = useMe();
  // sharing means owner groups: none to share with, no switch
  const canShare = (me?.groups.length ?? 0) > 0;
  const kind = kindFor(repoUrl);
  const host = repoLocation(repoUrl)?.host;
  const usable = usableCredentials(credentials, repoUrl, appSlug);
  // the current one stays listed even if the URL no longer fits it
  const current = value.mode === "existing" ? credentials.find((c) => c.id === value.id) : undefined;
  const options = current && !usable.includes(current) ? [current, ...usable] : usable;

  let selected = NONE;
  if (value.mode === "existing") selected = value.id;
  else if (value.mode === "new") selected = NEW;

  const select = (v: string) => {
    if (v === NONE) onChange({ mode: "none" });
    else if (v === NEW)
      onChange({ mode: "new", credential: emptyNewCredential(newCredentialName(slug, credentials)) });
    else onChange({ mode: "existing", id: v });
  };

  const repoHint = () => {
    if (!repoUrl.trim()) return "enter the repository URL first";
    if (repoLocation(repoUrl)?.transport === "http")
      return "credentials need an https:// or SSH URL: a token is never sent in clear text";
    if (!kind) return "not a repository URL";
    return `credentials for ${host} over ${kind === "https_token" ? "HTTPS" : "SSH"}`;
  };

  return (
    <Stack spacing={2}>
      <TextField
        label="Repository access"
        size="small"
        select
        value={selected}
        onChange={(e) => select(e.target.value)}
        helperText={repoHint()}
      >
        <MenuItem value={NONE}>None — public repository</MenuItem>
        {options.map((c) => (
          <MenuItem key={c.id} value={c.id}>
            {credentialLabel(c)}
          </MenuItem>
        ))}
        <MenuItem value={NEW} disabled={!kind}>
          New credential…
        </MenuItem>
      </TextField>
      {value.mode === "new" && kind && (
        <NewCredentialFields
          value={value}
          onChange={onChange}
          host={host ?? ""}
          kind={kind}
          canShare={canShare}
        />
      )}
    </Stack>
  );
}

function NewCredentialFields({
  value,
  onChange,
  host,
  kind,
  canShare,
}: Readonly<{
  value: Extract<RepositoryAccessChoice, { mode: "new" }>;
  onChange: (choice: RepositoryAccessChoice) => void;
  host: string;
  kind: GitCredentialKind;
  canShare: boolean;
}>) {
  const c = value.credential;
  const set = (patch: Partial<typeof c>) => onChange({ mode: "new", credential: { ...c, ...patch } });
  return (
    <Stack spacing={2}>
      <Typography variant="body2" color="text.secondary">
        {KIND_LABELS[kind]} for <b>{host}</b>, only ever sent there. It&apos;s stored encrypted and
        can&apos;t be read back; its access to the branch is tested when you save.
      </Typography>
      <TextField
        label="Credential name"
        size="small"
        value={c.name}
        onChange={(e) => set({ name: e.target.value })}
        helperText="unique; the CLI and orbital.toml refer to it by name"
      />
      {kind === "https_token" ? (
        <Stack direction="row" spacing={2}>
          <TextField
            label="Token"
            size="small"
            type="password"
            fullWidth
            autoComplete="off"
            value={c.token}
            onChange={(e) => set({ token: e.target.value })}
            helperText="a read-only token (GitHub: fine-grained, Contents: read)"
          />
          <TextField
            label="Username (optional)"
            size="small"
            sx={{ minWidth: 180 }}
            placeholder="x-access-token"
            value={c.username}
            onChange={(e) => set({ username: e.target.value })}
            helperText="GitLab: oauth2"
          />
        </Stack>
      ) : (
        <>
          <TextField
            label="Private key"
            size="small"
            multiline
            minRows={4}
            autoComplete="off"
            placeholder={"-----BEGIN OPENSSH PRIVATE KEY-----\n…"}
            value={c.privateKey}
            onChange={(e) => set({ privateKey: e.target.value })}
            slotProps={{ input: { sx: { fontFamily: mono, fontSize: "0.75rem" } } }}
            helperText="an unencrypted deploy key with read access"
          />
          <TextField
            label="Known hosts"
            size="small"
            multiline
            minRows={2}
            placeholder={`${host || "github.com"} ssh-ed25519 AAAA…`}
            value={c.knownHosts}
            onChange={(e) => set({ knownHosts: e.target.value })}
            slotProps={{ input: { sx: { fontFamily: mono, fontSize: "0.75rem" } } }}
            helperText={`the host's keys: ssh-keyscan ${host || "HOST"} (check them against the host's published fingerprints)`}
          />
        </>
      )}
      {canShare && (
        <FormControlLabel
          control={<Switch checked={c.share} onChange={(e) => set({ share: e.target.checked })} />}
          label={
            <Typography variant="body2">
              Share with my groups, so that their other apps can use it too
            </Typography>
          }
        />
      )}
      {canShare && c.share && (
        <Alert severity="info" variant="outlined">
          Creators in your groups will be able to deploy any repository this credential can read.
        </Alert>
      )}
    </Stack>
  );
}
