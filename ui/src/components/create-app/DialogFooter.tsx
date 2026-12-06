"use client";

import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import DialogActions from "@mui/material/DialogActions";
import Typography from "@mui/material/Typography";
import { TomlLink } from "@/components/create-app/TomlPreview";
import type { CreateAppForm } from "@/components/create-app/useCreateAppForm";

// The orbital.toml link, why Deploy is disabled, Cancel and Deploy.
export default function DialogFooter({
  form,
  onClose,
}: Readonly<{ form: CreateAppForm; onClose: () => void }>) {
  const { blocker, busy } = form;
  return (
    <DialogActions
      sx={{ px: 3, pb: 2.5, pt: 1.5, flexWrap: "wrap", gap: 1, "& > :not(style) ~ :not(style)": { ml: 0 } }}
    >
      <Box sx={{ flex: "1 1 240px", minWidth: 0 }}>
        <TomlLink open={form.tomlOpen} onToggle={() => form.setTomlOpen((o) => !o)} />
      </Box>
      {blocker && !busy && (
        <Typography id="new-app-blocker" variant="body2" color="text.secondary">
          {blocker}
        </Typography>
      )}
      <Button onClick={onClose}>Cancel</Button>
      <Button
        variant="contained"
        loading={busy}
        disabled={!form.canSubmit}
        onClick={form.submit}
        aria-describedby={blocker ? "new-app-blocker" : undefined}
      >
        {form.texts.action(form.effectiveSlug)}
      </Button>
    </DialogActions>
  );
}
