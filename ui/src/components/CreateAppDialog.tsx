"use client";

import Alert from "@mui/material/Alert";
import Dialog from "@mui/material/Dialog";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import { useTheme } from "@mui/material/styles";
import useMediaQuery from "@mui/material/useMediaQuery";
import AppTypeFields, { TypeCards } from "@/components/create-app/AppTypeFields";
import AudienceSection from "@/components/create-app/AudienceSection";
import DialogFooter from "@/components/create-app/DialogFooter";
import RepoField from "@/components/create-app/RepoField";
import SettingsRows from "@/components/create-app/SettingsRows";
import { TomlPreview } from "@/components/create-app/TomlPreview";
import { useCreateAppForm } from "@/components/create-app/useCreateAppForm";
import type { AppOut } from "@/lib/types";

// The New app dialog (issue #406: repository first); with `source`, a clone
// of that app (issue #385): the form starts from its settings (the name
// empty, the type selectable), and what the form doesn't show (owner groups,
// hibernation, polling, secrets) is the source's. Mount it afresh for each
// source: the form starts from it.
//
// The repository is inspected as it's typed (POST /repos/inspect): the name,
// app type, main file and branch follow what's found until the user sets
// them. The check never blocks the deploy. The form's state and logic are in
// create-app/useCreateAppForm; its sections in create-app/.
export default function CreateAppDialog({
  open,
  onClose,
  source,
}: {
  readonly open: boolean;
  readonly onClose: () => void;
  readonly source?: AppOut;
}) {
  const theme = useTheme();
  const fullScreen = useMediaQuery(theme.breakpoints.down("sm"));
  const form = useCreateAppForm({ open, onClose, source });

  return (
    <Dialog
      open={open}
      onClose={onClose}
      maxWidth="md"
      fullWidth
      fullScreen={fullScreen}
      aria-describedby="new-app-intro"
    >
      <DialogTitle sx={{ pb: 0.5 }}>{form.texts.title}</DialogTitle>
      <DialogContent onKeyDown={form.onKeyDown}>
        <Typography id="new-app-intro" variant="body2" color="text.secondary" sx={{ mb: 2.5 }}>
          {form.texts.intro}
        </Typography>
        <Stack spacing={3}>
          {form.error && <Alert severity="error">{form.error}</Alert>}
          <RepoField form={form} />
          <TypeCards form={form} />
          <AppTypeFields form={form} />
          <AudienceSection form={form} />
          <SettingsRows form={form} />
          <TomlPreview open={form.tomlOpen} toml={form.toml} />
        </Stack>
      </DialogContent>
      <DialogFooter form={form} onClose={onClose} />
    </Dialog>
  );
}
