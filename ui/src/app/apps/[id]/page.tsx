"use client";

import ArrowBackIcon from "@mui/icons-material/ArrowBack";
import BoltIcon from "@mui/icons-material/Bolt";
import ContentCopyIcon from "@mui/icons-material/ContentCopy";
import LaunchIcon from "@mui/icons-material/Launch";
import LockOutlinedIcon from "@mui/icons-material/LockOutlined";
import PushPinOutlinedIcon from "@mui/icons-material/PushPinOutlined";
import ReplayIcon from "@mui/icons-material/Replay";
import RestartAltIcon from "@mui/icons-material/RestartAlt";
import SecurityIcon from "@mui/icons-material/Security";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Chip from "@mui/material/Chip";
import IconButton from "@mui/material/IconButton";
import Skeleton from "@mui/material/Skeleton";
import Snackbar from "@mui/material/Snackbar";
import Stack from "@mui/material/Stack";
import Tab from "@mui/material/Tab";
import Tabs from "@mui/material/Tabs";
import Tooltip from "@mui/material/Tooltip";
import Typography from "@mui/material/Typography";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import CopyField from "@/components/CopyField";
import CreateAppDialog from "@/components/CreateAppDialog";
import StateChip from "@/components/StateChip";
import AnalyticsTab from "@/components/detail/AnalyticsTab";
import BuildsTab from "@/components/detail/BuildsTab";
import LogsTab from "@/components/detail/LogsTab";
import MetricsTab from "@/components/detail/MetricsTab";
import OverviewTab from "@/components/detail/OverviewTab";
import SecretsTab from "@/components/detail/SecretsTab";
import SecurityTab from "@/components/detail/SecurityTab";
import SettingsTab from "@/components/detail/SettingsTab";
import SharingTab from "@/components/detail/SharingTab";
import { deployApp, rebootApp, requestScan, useApp, useMe, wakeApp } from "@/lib/api";
import { mono } from "@/theme";

const ALL_TABS = [
  "Overview",
  "Metrics",
  "Analytics",
  "Logs",
  "Builds",
  "Security",
  "Secrets",
  "Sharing",
  "Settings",
] as const;
const VIEWER_TABS = ["Overview", "Metrics", "Analytics", "Logs", "Builds", "Security"] as const;

export default function AppDetail() {
  const { id } = useParams<{ id: string }>();
  const { data: app, error, isLoading, mutate } = useApp(id);
  const { data: me } = useMe();
  const [tab, setTab] = useState(0);
  const [snack, setSnack] = useState("");
  const [cloning, setCloning] = useState(false);
  const readOnly = me?.role === "viewer";
  const tabs = readOnly ? VIEWER_TABS : ALL_TABS;

  const act = async (fn: () => Promise<unknown>, msg: string) => {
    try {
      await fn();
      setSnack(msg);
      mutate();
    } catch (e) {
      setSnack(e instanceof Error ? e.message : String(e));
    }
  };

  if (error)
    return (
      <Stack spacing={2} sx={{ alignItems: "flex-start" }}>
        <Alert severity="error">app not found ({String(error.message ?? error)})</Alert>
        <Button component={Link} href="/" startIcon={<ArrowBackIcon />}>
          Back to apps
        </Button>
      </Stack>
    );

  if (isLoading || !app) return <Skeleton variant="rounded" height={320} />;

  // static apps have no runtime secrets mechanism (nginx serves static
  // files, no st.secrets equivalent) - the API rejects secrets_toml for them
  const visibleTabs =
    app.app_type === "static" ? tabs.filter((t) => t !== "Secrets") : tabs;

  return (
    <>
      <Stack direction="row" spacing={1.5} sx={{ alignItems: "center", mb: 0.5 }}>
        <IconButton component={Link} href="/" size="small" aria-label="back">
          <ArrowBackIcon fontSize="small" />
        </IconButton>
        <Typography variant="h5">{app.slug}</Typography>
        {!app.public && (
          <Chip
            size="small"
            icon={<LockOutlinedIcon />}
            label={app.allowed_groups.length ? app.allowed_groups.join(", ") : "signed-in users"}
            variant="outlined"
          />
        )}
        <StateChip state={app.state} testId="app-state" />
        <Box sx={{ flexGrow: 1 }} />
        <Tooltip title="Open app">
          <span>
            <Button
              size="small"
              startIcon={<LaunchIcon />}
              disabled={!["running", "sleeping"].includes(app.state)}
              component="a"
              href={app.url}
              target="_blank"
              rel="noreferrer"
            >
              Open
            </Button>
          </span>
        </Tooltip>
        {!readOnly && (
          <>
            {app.state === "sleeping" && (
              <Button
                size="small"
                variant="contained"
                startIcon={<BoltIcon />}
                onClick={() => act(() => wakeApp(app.id), "waking up")}
              >
                Wake now
              </Button>
            )}
            <Tooltip
              describeChild
              title={
                app.pinned_commit
                  ? `Build the head of ${app.branch} and unpin the app`
                  : `Build the head of ${app.branch}`
              }
            >
              <Button
                size="small"
                startIcon={<ReplayIcon />}
                onClick={() => act(() => deployApp(app.id), "redeploy scheduled")}
              >
                Redeploy
              </Button>
            </Tooltip>
            <Button
              size="small"
              startIcon={<RestartAltIcon />}
              disabled={!["running", "deploy_failed"].includes(app.state)}
              onClick={() => act(() => rebootApp(app.id), "reboot scheduled")}
            >
              Reboot
            </Button>
            <Button
              size="small"
              startIcon={<SecurityIcon />}
              disabled={
                !app.current_build_id ||
                app.latest_scan?.status === "pending" ||
                app.latest_scan?.status === "running"
              }
              onClick={() => act(() => requestScan(app.id), "scan scheduled")}
            >
              Rescan
            </Button>
            <Tooltip
              describeChild
              title="A new app with this one's settings and secrets: how an app changes type"
            >
              <Button size="small" startIcon={<ContentCopyIcon />} onClick={() => setCloning(true)}>
                Clone
              </Button>
            </Tooltip>
          </>
        )}
      </Stack>

      <Box sx={{ ml: 5.5, mb: 2 }}>
        <CopyField
          value={app.url}
          href={["running", "sleeping"].includes(app.state) ? app.url : undefined}
        />
      </Box>

      {app.error && (
        <Alert severity="error" sx={{ mb: 2, whiteSpace: "pre-wrap" }}>
          {app.error}
        </Alert>
      )}

      {app.pinned_commit && (
        <Alert severity="info" icon={<PushPinOutlinedIcon />} sx={{ mb: 2 }}>
          Pinned to commit{" "}
          <Box component="span" sx={{ fontFamily: mono }}>{app.pinned_commit.slice(0, 10)}</Box>
          {app.current_build_id && <> (build {app.current_build_id})</>}: pushes and the git
          poll don&apos;t redeploy this app. Redeploy it to unpin it and build the head
          of {app.branch}.
        </Alert>
      )}

      <Tabs
        value={Math.min(tab, visibleTabs.length - 1)}
        onChange={(_, v) => setTab(v)}
        sx={{ borderBottom: 1, borderColor: "divider", mb: 3 }}
      >
        {visibleTabs.map((t) => (
          <Tab key={t} label={t} />
        ))}
      </Tabs>

      {visibleTabs[Math.min(tab, visibleTabs.length - 1)] === "Overview" && (
        <OverviewTab app={app} />
      )}
      {visibleTabs[tab] === "Metrics" && <MetricsTab appId={app.id} />}
      {visibleTabs[tab] === "Analytics" && <AnalyticsTab appId={app.id} />}
      {visibleTabs[tab] === "Logs" && <LogsTab appId={app.id} />}
      {visibleTabs[tab] === "Builds" && (
        <BuildsTab app={app} readOnly={readOnly} onRolledBack={(m) => { setSnack(m); mutate(); }} />
      )}
      {visibleTabs[tab] === "Security" && <SecurityTab appId={app.id} />}
      {visibleTabs[tab] === "Secrets" && (
        <SecretsTab appId={app.id} appType={app.app_type} onSaved={() => setSnack("secrets saved — app restarting")} />
      )}
      {visibleTabs[tab] === "Sharing" && (
        <SharingTab app={app} onSaved={() => { setSnack("sharing updated"); mutate(); }} />
      )}
      {visibleTabs[tab] === "Settings" && (
        <SettingsTab app={app} onSaved={(m) => { setSnack(m); mutate(); }} />
      )}

      {/* mounted per opening: the form starts from the app as it is then */}
      {cloning && <CreateAppDialog open source={app} onClose={() => setCloning(false)} />}

      <Snackbar
        open={!!snack}
        autoHideDuration={4000}
        onClose={() => setSnack("")}
        message={snack}
        anchorOrigin={{ vertical: "bottom", horizontal: "left" }}
      />
    </>
  );
}
