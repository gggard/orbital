"use client";

import Box from "@mui/material/Box";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import RepoCheck from "@/components/create-app/RepoCheck";
import type { CreateAppForm } from "@/components/create-app/useCreateAppForm";

// The repository URL, and what the check found there below it.
export default function RepoField({ form }: Readonly<{ form: CreateAppForm }>) {
  const { urlInvalid } = form;
  return (
    <Stack spacing={1}>
      <TextField
        label="Git repository URL"
        required
        fullWidth
        autoFocus={!form.isClone}
        placeholder="https://github.com/org/repo"
        value={form.repoUrl}
        onChange={(e) => {
          form.setRepoUrl(e.target.value);
          const input = (e.nativeEvent as InputEvent).inputType;
          form.setUrgent(input === "insertFromPaste" || input === "insertFromDrop");
        }}
        onBlur={() => form.setUrgent(true)}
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
        <RepoCheck inspection={form.inspection} withCredential={!!form.credentialId} />
      </Box>
    </Stack>
  );
}
