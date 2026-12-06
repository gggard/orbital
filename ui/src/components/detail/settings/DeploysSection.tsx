"use client";

import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Radio from "@mui/material/Radio";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useState } from "react";
import Time from "@/components/Time";
import type { AppOut } from "@/lib/types";
import { mono } from "@/theme";
import { fmt, intervalHelperText, limits } from "./form";
import { type SectionProps, readOnlyInput } from "./sectionProps";
import SettingsSection, { SubBlock } from "./SettingsSection";
import WebhookSecret from "./WebhookSecret";

type Outcome = NonNullable<AppOut["last_webhook"]>["outcome"];

// What the last delivery did (models.WebhookOutcome), in words, and whether
// it went well (success), was set aside (neutral) or failed (error).
export const OUTCOME_WORDS: Record<Outcome, [string, "success" | "neutral" | "error"]> = {
  accepted: ["accepted: deploy scheduled", "success"],
  ignored_event: ["ignored: not a push event", "neutral"],
  ignored_branch: ["ignored: another branch or a tag", "neutral"],
  branch_deleted: ["ignored: the branch was deleted", "neutral"],
  already_current: ["nothing to do: commit already built", "neutral"],
  pinned: ["ignored: the app is pinned", "neutral"],
  app_deleting: ["ignored: the app is being deleted", "neutral"],
  bad_signature: ["refused: missing or bad signature", "error"],
  secret_unreadable: ["refused: the webhook secret can't be read", "error"],
};

const OUTCOME_COLORS = { success: "success.main", neutral: "text.primary", error: "error.main" };

export function LastDelivery({ app }: Readonly<{ app: AppOut }>) {
  const last = app.last_webhook;
  if (!last)
    return (
      <Typography variant="body2" color="text.secondary">
        Last delivery: none yet
      </Typography>
    );
  const [words, tone] = OUTCOME_WORDS[last.outcome] ?? [last.outcome, "neutral"];
  return (
    <Typography variant="body2" color="text.secondary" data-testid="last-delivery">
      Last delivery: <Time value={last.at} /> ·{" "}
      <Box component="span" sx={{ color: OUTCOME_COLORS[tone], fontWeight: 600 }}>
        {words}
      </Box>
      {last.commit && (
        <>
          {" "}
          (
          <Box component="span" sx={{ fontFamily: mono }} title={last.commit}>
            {last.commit.slice(0, 7)}
          </Box>
          )
        </>
      )}
    </Typography>
  );
}

function ModeCard({
  checked,
  disabled,
  onSelect,
  title,
  subtitle,
  value,
}: Readonly<{
  checked: boolean;
  disabled: boolean;
  onSelect: () => void;
  title: string;
  subtitle: string;
  value: string;
}>) {
  return (
    <Box
      component="label"
      sx={{
        display: "flex",
        alignItems: "flex-start",
        gap: 0.5,
        p: 1.25,
        pr: 2,
        border: checked ? 2 : 1,
        // the border width changes: keep the content in place
        m: checked ? 0 : "1px",
        borderColor: checked ? "primary.main" : "divider",
        borderRadius: 1,
        cursor: disabled ? "default" : "pointer",
        bgcolor: checked ? "action.hover" : "transparent",
        "&:focus-within": { outline: 2, outlineColor: "primary.main", outlineOffset: 2 },
      }}
    >
      <Radio
        size="small"
        checked={checked}
        disabled={disabled && !checked}
        onChange={onSelect}
        value={value}
        name="deploy-on"
        sx={{ p: 0.5 }}
      />
      <Box>
        <Typography variant="body2" sx={{ fontWeight: 600 }}>
          {title}
        </Typography>
        <Typography variant="caption" color="text.secondary">
          {subtitle}
        </Typography>
      </Box>
    </Box>
  );
}

export default function DeploysSection(
  props: Readonly<SectionProps & { onSaved: (msg: string) => void }>,
) {
  const { app, me, values: v, set, errors, readOnly, onSaved } = props;
  const l = limits(me);
  const [copied, setCopied] = useState(false);
  const webhookUrl =
    typeof window === "undefined" ? app.webhook_path : `${window.location.origin}${app.webhook_path}`;
  let every = "";
  if (v.pollMinutes !== "") every = `${fmt(Number(v.pollMinutes))} min`;
  else if (l.pollDefaultMinutes !== null) every = `${fmt(l.pollDefaultMinutes)} min`;
  else every = "few minutes";

  const copy = () => {
    void navigator.clipboard?.writeText(webhookUrl);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  return (
    <SettingsSection
      id="deploys"
      description={
        <>
          How new commits on <b>{app.branch}</b> reach the app. Use the webhook; polling is the
          fallback for git hosts that can&apos;t call it.
        </>
      }
    >
      <Stack spacing={2.5}>
        <Box role="radiogroup" aria-label="Deploy on">
          <Typography variant="subtitle2" component="div" sx={{ mb: 1 }} aria-hidden>
            Deploy on
          </Typography>
          <Box sx={{ display: "grid", gap: 1.5, gridTemplateColumns: { xs: "1fr", sm: "1fr 1fr" } }}>
            <ModeCard
              value="webhook"
              checked={!v.pollEnabled}
              disabled={readOnly}
              onSelect={() => set("pollEnabled", false)}
              title="Push webhook"
              subtitle="instant · recommended"
            />
            <ModeCard
              value="poll"
              checked={v.pollEnabled}
              disabled={readOnly}
              onSelect={() => set("pollEnabled", true)}
              title="Webhook + polling"
              subtitle={`also checks ${app.branch} every ${every}`}
            />
          </Box>
        </Box>

        {v.pollEnabled && (
          <SubBlock id="polling">
            <Stack spacing={1}>
              <TextField
                label="Check interval (minutes)"
                type="number"
                size="small"
                sx={{ maxWidth: 260 }}
                placeholder={l.pollDefaultMinutes === null ? "platform default" : fmt(l.pollDefaultMinutes)}
                value={v.pollMinutes}
                onChange={(e) => set("pollMinutes", e.target.value)}
                error={!!errors.pollMinutes}
                slotProps={{
                  htmlInput: { min: l.pollMinMinutes ?? undefined },
                  input: readOnlyInput(readOnly),
                }}
                helperText={intervalHelperText(errors.pollMinutes, [
                  l.pollDefaultMinutes !== null && `platform default: ${fmt(l.pollDefaultMinutes)} min`,
                  l.pollMinMinutes !== null && `minimum: ${fmt(l.pollMinMinutes)} min`,
                ])}
              />
              {app.poll_enabled && (
                <Typography variant="body2" color="text.secondary">
                  Last checked: <Time value={app.last_polled_at} fallback="not yet" />
                </Typography>
              )}
              {app.poll_enabled && app.last_poll_error && (
                <Alert severity="warning" sx={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>
                  The last check failed: {app.last_poll_error}
                </Alert>
              )}
            </Stack>
          </SubBlock>
        )}

        <SubBlock id="webhook">
          <Typography component="h3" variant="subtitle2" sx={{ mb: 1 }}>
            Webhook URL
          </Typography>
          {readOnly ? (
            <Typography variant="body2" color="text.secondary">
              Only the app&apos;s managers see the webhook URL: it lets anyone who has it redeploy the
              app.
            </Typography>
          ) : (
            <>
              <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
                <TextField
                  size="small"
                  fullWidth
                  value={webhookUrl}
                  slotProps={{
                    input: { readOnly: true, sx: { fontFamily: mono, fontSize: "0.8rem" } },
                    htmlInput: {
                      "aria-label": "Webhook URL",
                      onFocus: (e: React.FocusEvent<HTMLInputElement>) => e.target.select(),
                    },
                  }}
                />
                <Button variant="outlined" onClick={copy} aria-label="Copy the webhook URL">
                  {copied ? "Copied" : "Copy"}
                </Button>
              </Stack>
              <Typography variant="caption" color="text.secondary" component="div" sx={{ mt: 0.5 }}>
                Add it as a push webhook (GitHub, GitLab, Gitea): pushes to {app.branch} redeploy the
                app, other branches are ignored
                {app.pinned_commit ? ", and so are all pushes while the app is pinned" : ""}.
              </Typography>
            </>
          )}
          <Box sx={{ mt: 1 }}>
            <LastDelivery app={app} />
          </Box>
        </SubBlock>

        <SubBlock id="webhook-secret">
          <WebhookSecret app={app} onSaved={onSaved} readOnly={readOnly} />
        </SubBlock>
      </Stack>
    </SettingsSection>
  );
}
