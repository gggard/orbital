"use client";

import BedtimeOutlinedIcon from "@mui/icons-material/BedtimeOutlined";
import PushPinOutlinedIcon from "@mui/icons-material/PushPinOutlined";
import Box from "@mui/material/Box";
import Card from "@mui/material/Card";
import CardContent from "@mui/material/CardContent";
import Chip from "@mui/material/Chip";
import Divider from "@mui/material/Divider";
import MuiLink from "@mui/material/Link";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import Link from "next/link";
import type { ReactNode } from "react";
import Sparkline from "@/components/Sparkline";
import Time from "@/components/Time";
import RecentDeploys, { tabHref } from "@/components/detail/RecentDeploys";
import { useAppMetrics, useBuilds, useMe } from "@/lib/api";
import { fmtCpu, fmtMem } from "@/lib/format";
import type { AppOut, BuildOut, MetricsOut } from "@/lib/types";
import { chartColors, mono } from "@/theme";

// -- pure helpers (unit-tested directly) ----------------------------------------

/** Who can open the app, in words. */
export function visibilityLabel(app: AppOut): string {
  if (app.public) return "public";
  const scope = app.allowed_groups.length ? app.allowed_groups.join(", ") : "any signed-in user";
  return `private — ${scope}`;
}

/** A duration in hours, short: "30 min", "2 h", "1.5 h". */
export function fmtHours(hours: number): string {
  if (hours < 1) return `${Math.round(hours * 60)} min`;
  return `${Number.isInteger(hours) ? hours : Number(hours.toFixed(1))} h`;
}

/** The app's hibernation policy, in words (a sentence start, capitalised). */
export function hibernationLabel(app: AppOut, platformHours: number | null): string {
  if (!app.hibernate_enabled) return "Never sleeps (hibernation off)";
  if (app.hibernate_after_seconds) return `Sleeps after ${fmtHours(app.hibernate_after_seconds / 3600)} idle`;
  if (platformHours !== null) return `Sleeps after ${fmtHours(platformHours)} idle (platform default)`;
  return "Sleeps after the platform default idle time";
}

/** The app's newest build, when the app serves an older one (a rollback,
 * or a newer build that failed or still runs), else null. */
export function newerBuild(builds: BuildOut[] | undefined, servingId: string | null): BuildOut | null {
  const latest = builds?.at(-1);
  if (!builds || !latest || !servingId) return null;
  return latest.id !== servingId && builds.some((b) => b.id === servingId) ? latest : null;
}

const WEBHOOK_OUTCOMES: Record<
  NonNullable<AppOut["last_webhook"]>["outcome"],
  { text: string; color: "success.main" | "text.secondary" | "error.main" }
> = {
  accepted: { text: "last delivery ok", color: "success.main" },
  already_current: { text: "last delivery ok, already up to date", color: "success.main" },
  ignored_event: { text: "last delivery ignored: not a push", color: "text.secondary" },
  ignored_branch: { text: "last push was to another branch", color: "text.secondary" },
  branch_deleted: { text: "last push deleted the branch", color: "error.main" },
  pinned: { text: "last push ignored: the app is pinned", color: "text.secondary" },
  app_deleting: { text: "last push ignored: the app is being deleted", color: "text.secondary" },
  bad_signature: { text: "last delivery rejected: bad signature", color: "error.main" },
  secret_unreadable: { text: "last delivery failed: webhook secret unreadable", color: "error.main" },
};

/** The last webhook delivery's outcome, in words. */
export function webhookOutcome(outcome: NonNullable<AppOut["last_webhook"]>["outcome"]) {
  return WEBHOOK_OUTCOMES[outcome] ?? { text: outcome, color: "text.secondary" as const };
}

/** The repository URL without scheme and `.git`, for display. */
export function shortRepo(url: string): string {
  return url.replace(/^[a-z+]+:\/\//i, "").replace(/^git@([^:]+):/, "$1/").replace(/\.git$/, "");
}

/** The deployed state's headline facts, for the Live card. */
export type LiveStatus =
  | { kind: "never"; building: boolean; failed: boolean }
  | { kind: "serving" };

export function liveStatus(app: AppOut): LiveStatus {
  if (app.current_commit || app.deployed_build_id) return { kind: "serving" };
  return {
    kind: "never",
    building: ["created", "building", "deploying"].includes(app.state),
    failed: app.state === "build_failed" || app.state === "deploy_failed",
  };
}

// -- pieces -------------------------------------------------------------------------

function Label({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <Typography variant="body2" color="text.secondary" component="div">
      {children}
    </Typography>
  );
}

function Fact({ label, children }: Readonly<{ label: ReactNode; children: ReactNode }>) {
  return (
    <Box sx={{ minWidth: 0 }}>
      <Label>{label}</Label>
      <Typography variant="body1" component="div" sx={{ wordBreak: "break-word" }}>
        {children}
      </Typography>
    </Box>
  );
}

const Mono = ({ children, title }: Readonly<{ children: ReactNode; title?: string }>) => (
  <Box component="span" sx={{ fontFamily: mono }} title={title}>
    {children}
  </Box>
);

function Usage({
  title,
  value,
  values,
  color,
  ariaLabel,
}: Readonly<{ title: string; value: string; values: number[]; color: string; ariaLabel: string }>) {
  return (
    <Box sx={{ minWidth: 0 }}>
      <Label>{title}</Label>
      <Typography variant="h6" component="div" sx={{ fontFamily: mono, lineHeight: 1.4 }}>
        {value}
      </Typography>
      {values.length > 1 ? (
        <Box role="img" aria-label={ariaLabel} sx={{ mt: 0.5, lineHeight: 0 }}>
          <Sparkline values={values} color={color} width={120} height={20} />
        </Box>
      ) : (
        <Typography variant="body2" color="text.secondary" role="img" aria-label={ariaLabel}>
          no samples yet
        </Typography>
      )}
    </Box>
  );
}

function UsageFacts({ metrics, awake }: Readonly<{ metrics: MetricsOut | undefined; awake: boolean }>) {
  const limits = metrics?.limits;
  const current = awake && metrics?.available ? metrics.current : null;
  const series = awake && metrics?.available ? metrics.series : [];
  const cpuTitle = limits ? `CPU · limit ${fmtCpu(limits.cpu)}` : "CPU";
  const memTitle = limits ? `Memory · limit ${fmtMem(limits.mem)}` : "Memory";
  const cpuPct = current && limits ? Math.round((current.cpu / limits.cpu) * 100) : null;
  const memPct = current && limits ? Math.round((current.mem / limits.mem) * 100) : null;
  return (
    <>
      <Usage
        title={cpuTitle}
        value={current ? fmtCpu(current.cpu) : "—"}
        values={series.map((p) => p.cpu)}
        color={chartColors.cpu}
        ariaLabel={current ? `CPU over the last 30 minutes, now ${cpuPct}% of the limit` : "no CPU samples"}
      />
      <Usage
        title={memTitle}
        value={current ? fmtMem(current.mem) : "—"}
        values={series.map((p) => p.mem)}
        color={chartColors.mem}
        ariaLabel={
          current ? `Memory over the last 30 minutes, now ${memPct}% of the limit` : "no memory samples"
        }
      />
    </>
  );
}

function RestartsFact({ restarts }: Readonly<{ restarts: MetricsOut["restarts"] | undefined }>) {
  let note: ReactNode = "not reported";
  if (restarts && restarts.count > 0) {
    note = (
      <>
        last <Time value={restarts.last_at} fallback="at an unknown time" />
        {restarts.last_reason && <> · {restarts.last_reason}</>}
      </>
    );
  } else if (restarts) {
    note = "since the last deploy";
  }
  return (
    <Fact label="Restarts">
      <Box sx={{ fontWeight: 600, color: restarts?.count ? "warning.main" : undefined }}>
        {restarts ? restarts.count.toLocaleString() : "—"}
      </Box>
      <Typography variant="body2" color="text.secondary" component="div">
        {note}
      </Typography>
    </Fact>
  );
}

function LiveCard({ app, builds }: Readonly<{ app: AppOut; builds: BuildOut[] | undefined }>) {
  const { data: me } = useMe();
  const { data: metrics } = useAppMetrics(app.id);
  const status = liveStatus(app);
  const serving = app.deployed_build_id ?? app.current_build_id;
  const newer = newerBuild(builds, serving);
  // a sleeping app has no pods; any other serves, or has no samples yet
  const awake = app.state !== "sleeping";
  const restarts = metrics?.restarts;
  const platformHours = me ? me.hibernation_timeout_seconds / 3600 : null;
  const buildsLink = (
    <MuiLink component={Link} href={tabHref(app.id, "builds")} sx={{ fontWeight: 600 }}>
      View build log →
    </MuiLink>
  );

  return (
    <Card>
      <CardContent>
        <Typography variant="h6" component="h2" gutterBottom>
          Live
        </Typography>

        {status.kind === "never" ? (
          <Stack spacing={1} data-testid="never-deployed">
            <Typography variant="body1">Not deployed yet.</Typography>
            <Typography variant="body2" color="text.secondary">
              {status.building && "The first build is in progress; the app goes live when it succeeds."}
              {status.failed && <>The first build failed. {buildsLink}</>}
              {!status.building && !status.failed && "Redeploy to build it."}
            </Typography>
          </Stack>
        ) : (
          <Box
            sx={{
              display: "grid",
              gridTemplateColumns: { xs: "1fr 1fr", md: "repeat(4, 1fr)" },
              gap: 2,
            }}
          >
            <Fact label="Deployed">
              <Box sx={{ fontWeight: 600 }}>
                <Time value={app.deployed_at} fallback="—" />
              </Box>
              {app.current_commit && (
                <Typography variant="body2" color="text.secondary" component="div">
                  <Mono title={app.current_commit}>{app.current_commit.slice(0, 7)}</Mono>
                </Typography>
              )}
            </Fact>
            <RestartsFact restarts={restarts} />
            <UsageFacts metrics={metrics} awake={awake} />
          </Box>
        )}

        {newer && (
          <Typography
            variant="body2"
            data-testid="older-build"
            sx={{ mt: 2, color: newer.phase === "failed" ? "error.main" : "warning.main" }}
          >
            {newer.phase === "failed" && (
              <>
                The latest build ({newer.id}) failed; still serving{" "}
                <Mono>{app.current_commit?.slice(0, 7) ?? serving}</Mono>. {buildsLink}
              </>
            )}
            {(newer.phase === "pending" || newer.phase === "running") && (
              <>
                Building {newer.commit_sha ? <Mono>{newer.commit_sha.slice(0, 7)}</Mono> : `build ${newer.id}`}
                …; still serving <Mono>{app.current_commit?.slice(0, 7) ?? serving}</Mono>.
              </>
            )}
            {newer.phase === "succeeded" && (
              <>Serving an older build than the latest ({newer.id}).</>
            )}
          </Typography>
        )}

        <Divider sx={{ my: 2 }} />
        <Stack spacing={1}>
          {app.pinned_commit && (
            <Stack direction="row" spacing={1} sx={{ alignItems: "center" }} data-testid="pinned">
              <PushPinOutlinedIcon fontSize="small" sx={{ color: "text.secondary" }} />
              <Typography variant="body2">
                Pinned to <Mono title={app.pinned_commit}>{app.pinned_commit.slice(0, 7)}</Mono>: pushes and
                the git poll don&apos;t redeploy it.
              </Typography>
            </Stack>
          )}
          <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
            <BedtimeOutlinedIcon fontSize="small" sx={{ color: "text.secondary" }} />
            <Typography variant="body2" data-testid="hibernation">
              {app.state === "sleeping" ? (
                <>Sleeping: the next visit wakes it</>
              ) : (
                hibernationLabel(app, platformHours)
              )}
              {app.last_active_at && status.kind === "serving" && (
                <>
                  {" "}
                  · last visit <Time value={app.last_active_at} />
                </>
              )}
            </Typography>
          </Stack>
        </Stack>
      </CardContent>
    </Card>
  );
}

function DefinitionFacts({ app }: Readonly<{ app: AppOut }>) {
  if (app.app_type === "static")
    return (
      <>
        <Fact label="Output directory">
          <Mono>{app.output_dir}</Mono>
        </Fact>
        <Fact label="Build command">{app.build_command ? <Mono>{app.build_command}</Mono> : "none"}</Fact>
      </>
    );
  if (app.app_type === "python")
    return (
      <>
        <Box sx={{ gridColumn: "1 / -1" }}>
          <Fact label="Start command">
            <Mono>{app.start_command}</Mono>
          </Fact>
        </Box>
        <Fact label="Health check">
          <Mono>{app.health_path}</Mono>
        </Fact>
      </>
    );
  return (
    <Fact label="Main file">
      <Mono>{app.main_file}</Mono>
    </Fact>
  );
}

function DeploysOn({ app }: Readonly<{ app: AppOut }>) {
  const webhook = app.last_webhook;
  const lines: ReactNode[] = [];
  if (app.webhook_path || webhook || app.webhook_secret_set) {
    const outcome = webhook && webhookOutcome(webhook.outcome);
    lines.push(
      <div key="webhook">
        push webhook
        {outcome ? (
          <Box component="span" sx={{ color: outcome.color }}>
            {" "}
            · {outcome.text} <Time value={webhook.at} />
          </Box>
        ) : (
          <Box component="span" sx={{ color: "text.secondary" }}>
            {" "}
            · no delivery yet
          </Box>
        )}
      </div>,
    );
  }
  if (app.poll_enabled) {
    lines.push(
      <div key="poll">
        git poll
        {app.poll_interval_seconds && <> every {fmtHours(app.poll_interval_seconds / 3600)}</>}
        {app.last_poll_error ? (
          <Box component="span" sx={{ color: "error.main", display: "block", fontSize: "0.875rem" }}>
            last poll failed: {app.last_poll_error}
          </Box>
        ) : (
          app.last_polled_at && (
            <Box component="span" sx={{ color: "text.secondary" }}>
              {" "}
              · checked <Time value={app.last_polled_at} />
            </Box>
          )
        )}
      </div>,
    );
  }
  if (lines.length === 0) lines.push(<div key="manual">manual redeploys only</div>);
  return (
    <Fact label="Deploys on">
      {lines}
      {app.pinned_commit && (
        <Typography variant="body2" color="text.secondary">
          paused: the app is pinned, webhooks and the poll won&apos;t redeploy it
        </Typography>
      )}
    </Fact>
  );
}

function SourceCard({ app, readOnly }: Readonly<{ app: AppOut; readOnly: boolean }>) {
  const http = /^https?:\/\//.test(app.repo_url);
  return (
    <Card>
      <CardContent>
        <Typography variant="h6" component="h2" gutterBottom>
          Source
        </Typography>
        <Stack spacing={2}>
          <Fact label="Repository">
            {http ? (
              <MuiLink href={app.repo_url} target="_blank" rel="noreferrer" sx={{ fontFamily: mono }}>
                {shortRepo(app.repo_url)}
              </MuiLink>
            ) : (
              <Mono>{shortRepo(app.repo_url)}</Mono>
            )}
            {app.git_credential_name && (
              <Typography variant="body2" color="text.secondary">
                with credential{" "}
                <MuiLink component={Link} href="/credentials">
                  {app.git_credential_name}
                </MuiLink>
              </Typography>
            )}
          </Fact>
          <Box sx={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 2 }}>
            <Fact label="Branch">{app.branch}</Fact>
            <DefinitionFacts app={app} />
          </Box>
          <DeploysOn app={app} />
          {app.tags.length > 0 && (
            <Fact label="Tags">
              <Stack direction="row" spacing={0.5} sx={{ flexWrap: "wrap", rowGap: 0.5, mt: 0.5 }}>
                {app.tags.map((tag) => (
                  <Chip key={tag} size="small" label={tag} />
                ))}
              </Stack>
            </Fact>
          )}
          <Divider />
          <Typography variant="body2" color="text.secondary">
            Created <Time value={app.created_at} /> · id <Mono>{app.id}</Mono>
          </Typography>
          {!readOnly && (
            <MuiLink component={Link} href={tabHref(app.id, "settings")} sx={{ fontWeight: 600 }}>
              Edit in Settings →
            </MuiLink>
          )}
        </Stack>
      </CardContent>
    </Card>
  );
}

export default function OverviewTab({
  app,
  readOnly = false,
  onRolledBack,
}: Readonly<{
  app: AppOut;
  readOnly?: boolean;
  onRolledBack?: (message: string) => void;
}>) {
  const { data: builds } = useBuilds(app.id, app.state);
  return (
    <Box
      sx={{
        display: "grid",
        gridTemplateColumns: { xs: "minmax(0, 1fr)", md: "minmax(0, 2fr) minmax(0, 1fr)" },
        gap: 2,
        alignItems: "start",
      }}
    >
      <Stack spacing={2} sx={{ minWidth: 0 }}>
        <LiveCard app={app} builds={builds} />
        <RecentDeploys app={app} readOnly={readOnly} onRolledBack={onRolledBack} />
      </Stack>
      <SourceCard app={app} readOnly={readOnly} />
    </Box>
  );
}
