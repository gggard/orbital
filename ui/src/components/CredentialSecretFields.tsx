"use client";

import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import type { GitCredentialKind } from "@/lib/types";
import { mono } from "@/theme";

export interface CredentialSecret {
  username: string;
  token: string;
  privateKey: string;
  knownHosts: string;
}

// The secret of a new git credential (issue #356): a token (and the user name
// sent with it), or a deploy key and the host's known_hosts lines. Shared by
// the "Repository access" selector and the git credentials page. Write-only:
// nothing ever fills these from the API.
export default function CredentialSecretFields({
  kind,
  host,
  value,
  onChange,
}: Readonly<{
  kind: GitCredentialKind;
  host: string;
  value: CredentialSecret;
  onChange: (patch: Partial<CredentialSecret>) => void;
}>) {
  if (kind === "https_token") {
    return (
      <Stack direction="row" spacing={2}>
        <TextField
          label="Token"
          size="small"
          type="password"
          fullWidth
          autoComplete="off"
          value={value.token}
          onChange={(e) => onChange({ token: e.target.value })}
          helperText="a read-only token (GitHub: fine-grained, Contents: read)"
        />
        <TextField
          label="Username (optional)"
          size="small"
          sx={{ minWidth: 180 }}
          placeholder="x-access-token"
          value={value.username}
          onChange={(e) => onChange({ username: e.target.value })}
          helperText="GitLab: oauth2"
        />
      </Stack>
    );
  }
  const monoInput = { input: { sx: { fontFamily: mono, fontSize: "0.75rem" } } };
  return (
    <>
      <TextField
        label="Private key"
        size="small"
        multiline
        minRows={4}
        autoComplete="off"
        placeholder={"-----BEGIN OPENSSH PRIVATE KEY-----\n…"}
        value={value.privateKey}
        onChange={(e) => onChange({ privateKey: e.target.value })}
        slotProps={monoInput}
        helperText="an unencrypted deploy key with read access"
      />
      <TextField
        label="Known hosts"
        size="small"
        multiline
        minRows={2}
        placeholder={`${host || "github.com"} ssh-ed25519 AAAA…`}
        value={value.knownHosts}
        onChange={(e) => onChange({ knownHosts: e.target.value })}
        slotProps={monoInput}
        helperText={`the host's keys: ssh-keyscan ${host || "HOST"} (check them against the host's published fingerprints)`}
      />
    </>
  );
}
