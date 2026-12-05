"use client";

import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Typography from "@mui/material/Typography";
import { useRouter } from "next/navigation";
import { useState } from "react";
import ConfirmDialog from "@/components/ConfirmDialog";
import { deleteApp } from "@/lib/api";
import { volumeDeletionWarning } from "@/lib/storage";
import type { AppOut } from "@/lib/types";
import { mono } from "@/theme";
import SettingsSection from "./SettingsSection";

export default function DangerZone({ app }: Readonly<{ app: AppOut }>) {
  const router = useRouter();
  const [confirm, setConfirm] = useState(false);
  return (
    <SettingsSection id="danger">
      <Box
        sx={{
          display: "flex",
          flexWrap: { xs: "wrap", sm: "nowrap" },
          alignItems: "center",
          gap: 2,
          p: 2,
          border: 1,
          borderColor: "error.main",
          borderRadius: 1,
        }}
      >
        <Typography variant="body2" sx={{ flexGrow: 1 }}>
          Delete the app, its builds, images and secrets
          {app.storage_size ? ", and its persistent volume with all its data" : ""}. This cannot be
          undone: you&apos;ll type{" "}
          <Box component="b" sx={{ fontFamily: mono }}>
            {app.slug}
          </Box>{" "}
          to confirm.
        </Typography>
        <Button variant="outlined" color="error" onClick={() => setConfirm(true)} sx={{ flexShrink: 0 }}>
          Delete app
        </Button>
      </Box>
      <ConfirmDialog
        open={confirm}
        title={`Delete ${app.slug}?`}
        text={`${volumeDeletionWarning(app).trim()} Type the app slug ("${app.slug}") to confirm deletion.`.trim()}
        confirmLabel="Delete forever"
        requireText={app.slug}
        onClose={() => setConfirm(false)}
        onConfirm={async () => {
          setConfirm(false);
          await deleteApp(app.id);
          router.push("/");
        }}
      />
    </SettingsSection>
  );
}
