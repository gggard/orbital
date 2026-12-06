"use client";

import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import SettingsRow from "@/components/create-app/SettingsRow";
import { secretsSummary } from "@/components/create-app/repo";
import type { CreateAppForm } from "@/components/create-app/useCreateAppForm";
import RepositoryAccess from "@/components/RepositoryAccess";
import TagPicker from "@/components/TagPicker";
import { DATA_DIR } from "@/lib/storage";
import { mono } from "@/theme";

type FormProps = Readonly<{ form: CreateAppForm }>;

function SecretsRow({ form }: FormProps) {
  return (
    <SettingsRow
      title="Secrets"
      value={secretsSummary(form.secrets)}
      expanded={form.secretsOpen}
      onToggle={form.setSecretsOpen}
    >
      <TextField
        label="Secrets (TOML)"
        fullWidth
        multiline
        minRows={5}
        placeholder={'api_key = "..."\n\n[db]\nhost = "..."'}
        value={form.secrets}
        onChange={(e) => form.setSecrets(e.target.value)}
        slotProps={{
          input: { sx: { fontFamily: mono, fontSize: "0.8rem" } },
        }}
        helperText={
          form.isPython
            ? "TOML, in the file $ORBITAL_SECRETS_FILE names; never in orbital.toml"
            : "TOML, exposed to the app via st.secrets; never in orbital.toml"
        }
      />
    </SettingsRow>
  );
}

function StorageField({ form }: FormProps) {
  const { storageError } = form;
  return (
    <TextField
      label="Persistent storage (optional)"
      size="small"
      placeholder="e.g. 1Gi"
      value={form.storage}
      onChange={(e) => form.setStorage(e.target.value)}
      error={!!storageError}
      helperText={
        storageError ||
        form.texts.storageNote +
          `a volume of the app's own at ${DATA_DIR} ($ORBITAL_DATA_DIR), up to ${form.me?.storage_max_size}: ` +
          "it can grow later, never shrink, and is deleted with the app"
      }
    />
  );
}

function MoreRow({ form }: FormProps) {
  const { storageError } = form;
  const defaultBranch = !form.branchEdited && form.result?.default_branch;
  return (
    <SettingsRow
      title="Branch, tags & storage"
      value={form.moreSummary}
      tone={storageError ? "error" : undefined}
      expanded={form.moreOpen || !!storageError}
      onToggle={form.setMoreOpen}
    >
      <Stack spacing={2}>
        <TextField
          label="Branch"
          size="small"
          value={form.effectiveBranch}
          onChange={(e) => {
            form.setBranch(e.target.value);
            form.setBranchEdited(true);
          }}
          helperText={defaultBranch ? "the repository's default branch" : "pushes to it redeploy the app"}
        />
        <TagPicker
          value={form.tags}
          onChange={form.setTags}
          helperText="type to search existing tags or add a new one and press Enter"
        />
        {form.offersStorage && <StorageField form={form} />}
      </Stack>
    </SettingsRow>
  );
}

function AccessRow({ form }: FormProps) {
  const { access, needsCredential } = form;
  const unfinished = access.mode === "new" && !form.accessComplete;
  return (
    <SettingsRow
      title="Repository access"
      value={form.accessRow.summary}
      tone={form.accessRow.tone}
      expanded={form.accessOpen ?? (needsCredential || unfinished)}
      onToggle={form.setAccessOpen}
    >
      <Stack spacing={2}>
        {needsCredential && access.mode === "none" && (
          <Alert severity="info" variant="outlined">
            The repository asks for a credential: choose one that can read it, or create one
            with <b>New credential…</b>
          </Alert>
        )}
        <RepositoryAccess
          repoUrl={form.repoUrl}
          slug={form.effectiveSlug}
          source={form.texts.credentialSource}
          value={access}
          onChange={form.setAccess}
        />
      </Stack>
    </SettingsRow>
  );
}

// The summary rows: secrets (a new app's), branch, tags & storage, and
// repository access, each expanding to edit it.
export default function SettingsRows({ form }: FormProps) {
  return (
    <Box sx={{ borderTop: 1, borderColor: "divider" }}>
      {!form.isClone && !form.isStatic && <SecretsRow form={form} />}
      <MoreRow form={form} />
      <AccessRow form={form} />
    </Box>
  );
}
