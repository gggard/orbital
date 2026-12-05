"use client";

import Alert from "@mui/material/Alert";
import Button from "@mui/material/Button";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import { useState } from "react";
import ConfirmDialog from "@/components/ConfirmDialog";
import CopyField from "@/components/CopyField";
import { deleteWebhookSecret, rotateWebhookSecret } from "@/lib/api";
import type { AppOut } from "@/lib/types";

// The optional webhook secret (#365): once set, deliveries must carry the git
// host's signature. The secret is shown once, right after it's generated.
// An action of its own (POST/DELETE .../webhook-secret), not a field of the
// form: it applies at once.
export default function WebhookSecret({
  app,
  onSaved,
  readOnly,
}: Readonly<{ app: AppOut; onSaved: (msg: string) => void; readOnly: boolean }>) {
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [confirmRemove, setConfirmRemove] = useState(false);

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  const generate = () =>
    run(async () => {
      setSecret((await rotateWebhookSecret(app.id)).secret);
      onSaved("webhook secret generated");
    });
  const remove = () =>
    run(async () => {
      setConfirmRemove(false);
      setSecret("");
      await deleteWebhookSecret(app.id);
      onSaved("webhook secret removed");
    });

  return (
    <Stack spacing={1}>
      <Typography component="h3" variant="subtitle2">
        Signing secret
      </Typography>
      <Typography variant="body2" color="text.secondary">
        {app.webhook_secret_set
          ? "Set: deliveries must be signed with this app's webhook secret; unsigned ones are refused."
          : "Not set. Optional: with a secret, only deliveries signed by your git host are accepted."}
      </Typography>
      {secret && (
        <Alert severity="info">
          Paste it into the webhook&apos;s <b>Secret</b> field (GitHub, Gitea) or <b>Secret token</b>{" "}
          (GitLab) now: it won&apos;t be shown again.
          <CopyField value={secret} />
        </Alert>
      )}
      {error && <Alert severity="error">{error}</Alert>}
      {!readOnly && (
        <Stack direction="row" spacing={1}>
          <Button variant="outlined" size="small" loading={busy} onClick={generate}>
            {app.webhook_secret_set ? "Rotate secret" : "Generate secret"}
          </Button>
          {app.webhook_secret_set && (
            <Button color="error" size="small" disabled={busy} onClick={() => setConfirmRemove(true)}>
              Remove secret
            </Button>
          )}
        </Stack>
      )}
      <ConfirmDialog
        open={confirmRemove}
        title="Remove the webhook secret?"
        text="Unsigned deliveries to the webhook URL will redeploy the app again."
        confirmLabel="Remove"
        onConfirm={remove}
        onClose={() => setConfirmRemove(false)}
      />
    </Stack>
  );
}
