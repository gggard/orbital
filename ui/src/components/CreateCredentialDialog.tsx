"use client";

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import FormControl from "@mui/material/FormControl";
import FormControlLabel from "@mui/material/FormControlLabel";
import FormLabel from "@mui/material/FormLabel";
import Radio from "@mui/material/Radio";
import RadioGroup from "@mui/material/RadioGroup";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import ToggleButton from "@mui/material/ToggleButton";
import ToggleButtonGroup from "@mui/material/ToggleButtonGroup";
import Typography from "@mui/material/Typography";
import { useState } from "react";
import CredentialSecretFields, { type CredentialSecret } from "@/components/CredentialSecretFields";
import GroupPicker from "@/components/GroupPicker";
import { createGitCredential, useMe } from "@/lib/api";
import type { GitCredentialKind, GitCredentialOut, GitCredentialScope } from "@/lib/types";

const NAME_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$/;
// a bare host name: no scheme, port or path (the API checks it properly)
const HOST_RE = /^[A-Za-z0-9.-]+$/;
const EMPTY_SECRET: CredentialSecret = { username: "", token: "", privateKey: "", knownHosts: "" };

// "New credential" on the git credentials page (issue #356): any kind, for
// one app, for groups, or (admins) for every app. For one app it's then
// attached from the app's Repository access.
export default function CreateCredentialDialog({
  open,
  onClose,
  onCreated,
}: Readonly<{
  open: boolean;
  onClose: () => void;
  onCreated: (credential: GitCredentialOut) => void;
}>) {
  const { data: me } = useMe();
  const isAdmin = me?.role === "admin";
  const myGroups = me?.groups ?? [];
  const [name, setName] = useState("");
  const [kind, setKind] = useState<GitCredentialKind>("https_token");
  const [host, setHost] = useState("");
  const [secret, setSecret] = useState<CredentialSecret>(EMPTY_SECRET);
  const [scope, setScope] = useState<GitCredentialScope>("app");
  const [groups, setGroups] = useState<string[] | null>(null); // null: my groups
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const ownerGroups = groups ?? myGroups;
  const nameOk = NAME_RE.test(name.trim());
  const hostOk = HOST_RE.test(host.trim());
  const secretOk =
    kind === "https_token"
      ? secret.token.trim() !== ""
      : secret.privateKey.trim() !== "" && secret.knownHosts.trim() !== "";
  const scopeOk = scope !== "group" || ownerGroups.length > 0;
  const canSubmit = nameOk && hostOk && secretOk && scopeOk && !busy;

  const close = () => {
    setName("");
    setKind("https_token");
    setHost("");
    setSecret(EMPTY_SECRET);
    setScope("app");
    setGroups(null);
    setError("");
    onClose();
  };

  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      const created = await createGitCredential({
        name: name.trim(),
        kind,
        host: host.trim(),
        scope,
        ...(scope === "group" && { owner_groups: ownerGroups }),
        ...(kind === "https_token"
          ? { token: secret.token.trim(), ...(secret.username.trim() && { username: secret.username.trim() }) }
          : { private_key: secret.privateKey, known_hosts: secret.knownHosts }),
      });
      onCreated(created);
      close();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onClose={close} maxWidth="sm" fullWidth>
      <DialogTitle>New git credential</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ mt: 1 }}>
          {error && <Alert severity="error">{error}</Alert>}
          <Typography variant="body2" color="text.secondary">
            Stored encrypted and never shown again — not here, not in the CLI or the API.
          </Typography>
          <ToggleButtonGroup
            exclusive
            size="small"
            color="primary"
            value={kind}
            onChange={(_, v: GitCredentialKind | null) => v && setKind(v)}
            aria-label="kind"
          >
            <ToggleButton value="https_token">HTTPS token</ToggleButton>
            <ToggleButton value="ssh_key">SSH deploy key</ToggleButton>
          </ToggleButtonGroup>
          <Stack direction="row" spacing={2}>
            <TextField
              label="Name"
              required
              size="small"
              fullWidth
              value={name}
              onChange={(e) => setName(e.target.value)}
              error={name !== "" && !nameOk}
              helperText={
                name !== "" && !nameOk
                  ? "letters, digits, '.', '_' and '-'"
                  : "unique; apps, the CLI and orbital.toml refer to it by name"
              }
            />
            <TextField
              label="Host"
              required
              size="small"
              fullWidth
              placeholder="github.com"
              value={host}
              onChange={(e) => setHost(e.target.value)}
              error={host !== "" && !hostOk}
              helperText={
                host !== "" && !hostOk
                  ? "the host's name only: no https://, port or path"
                  : "it's only ever sent to this host"
              }
            />
          </Stack>
          <CredentialSecretFields
            kind={kind}
            host={host.trim()}
            value={secret}
            onChange={(patch) => setSecret({ ...secret, ...patch })}
          />
          <FormControl>
            {/* not focused: the theme's focus colour is red, which reads as an error */}
            <FormLabel id="credential-scope" focused={false} sx={{ typography: "body2", mb: 0.5 }}>
              Who can use it
            </FormLabel>
            <RadioGroup
              aria-labelledby="credential-scope"
              value={scope}
              onChange={(e) => setScope(e.target.value as GitCredentialScope)}
            >
              <FormControlLabel
                value="app"
                control={<Radio size="small" />}
                label={
                  <Typography variant="body2">
                    One app — yours until you attach it to an app (its Repository access), then
                    that app&apos;s
                  </Typography>
                }
              />
              <FormControlLabel
                value="group"
                control={<Radio size="small" />}
                disabled={!isAdmin && myGroups.length === 0}
                label={<Typography variant="body2">The apps of groups</Typography>}
              />
              {isAdmin && (
                <FormControlLabel
                  value="platform"
                  control={<Radio size="small" />}
                  label={<Typography variant="body2">Every app (platform-wide)</Typography>}
                />
              )}
            </RadioGroup>
          </FormControl>
          {scope === "group" && (
            <GroupPicker
              value={ownerGroups}
              onChange={setGroups}
              label="Groups"
              helperText={
                isAdmin
                  ? "creators in these groups can attach and delete it"
                  : "creators in these groups can attach and delete it — keep one of yours"
              }
            />
          )}
          {scope !== "app" && (
            <Alert severity="info" variant="outlined">
              {scope === "platform"
                ? "Every creator will be able to deploy any repository this credential can read."
                : "Creators in these groups will be able to deploy any repository this credential can read."}
            </Alert>
          )}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={close}>Cancel</Button>
        <Button variant="contained" loading={busy} disabled={!canSubmit} onClick={submit}>
          Create
        </Button>
      </DialogActions>
    </Dialog>
  );
}
