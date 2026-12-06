"use client";

import ArrowBackIcon from "@mui/icons-material/ArrowBack";
import BoltIcon from "@mui/icons-material/Bolt";
import CommitIcon from "@mui/icons-material/Commit";
import ContentCopyIcon from "@mui/icons-material/ContentCopy";
import LaunchIcon from "@mui/icons-material/Launch";
import LockOutlinedIcon from "@mui/icons-material/LockOutlined";
import MoreHorizIcon from "@mui/icons-material/MoreHoriz";
import PushPinOutlinedIcon from "@mui/icons-material/PushPinOutlined";
import ReplayIcon from "@mui/icons-material/Replay";
import RestartAltIcon from "@mui/icons-material/RestartAlt";
import SecurityIcon from "@mui/icons-material/Security";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Breadcrumbs from "@mui/material/Breadcrumbs";
import Button from "@mui/material/Button";
import Dialog from "@mui/material/Dialog";
import DialogActions from "@mui/material/DialogActions";
import DialogContent from "@mui/material/DialogContent";
import DialogContentText from "@mui/material/DialogContentText";
import DialogTitle from "@mui/material/DialogTitle";
import IconButton from "@mui/material/IconButton";
import MuiLink from "@mui/material/Link";
import ListItemIcon from "@mui/material/ListItemIcon";
import ListItemText from "@mui/material/ListItemText";
import Menu from "@mui/material/Menu";
import MenuItem from "@mui/material/MenuItem";
import Skeleton from "@mui/material/Skeleton";
import Snackbar from "@mui/material/Snackbar";
import Stack from "@mui/material/Stack";
import Tab from "@mui/material/Tab";
import Tabs from "@mui/material/Tabs";
import TextField from "@mui/material/TextField";
import Tooltip from "@mui/material/Tooltip";
import Typography from "@mui/material/Typography";
import Link from "next/link";
import { useParams, usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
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
import type { AppOut } from "@/lib/types";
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
type TabName = (typeof ALL_TABS)[number];

// A tab's `?tab=` value is its name in lower case: `/apps/<id>?tab=builds`.
// The overview has none.
const tabParam = (name: TabName) => name.toLowerCase();

/** The app's type and Python version, for the facts line. */
function typeLabel(app: AppOut): string {
  if (app.app_type === "static") return "Static site";
  const name = app.app_type === "python" ? "Python web app" : "Streamlit";
  return app.python_version ? `${name} · Python ${app.python_version}` : name;
}

/** High and critical findings of the latest finished scan (the Security tab's badge). */
function highFindings(app: AppOut): number {
  const scan = app.latest_scan;
  if (scan?.status !== "succeeded") return 0;
  return scan.high_count + scan.critical_count;
}

const FULL_SHA = /^[0-9a-f]{40}$/i;

/** Whether the app's URL answers: running, asleep (a visit wakes it), or an
 * earlier deploy still serving while a new build runs or failed. */
function reachable(app: AppOut): boolean {
  if (app.state === "running" || app.state === "sleeping") return true;
  return !!app.current_commit && ["building", "deploying", "build_failed"].includes(app.state);
}

function DeployCommitDialog({
  app,
  onClose,
  onDeploy,
}: Readonly<{ app: AppOut; onClose: () => void; onDeploy: (commit: string) => void }>) {
  const [commit, setCommit] = useState("");
  const value = commit.trim();
  const valid = FULL_SHA.test(value);
  const invalid = value !== "" && !valid;
  return (
    <Dialog open onClose={onClose} maxWidth="xs" fullWidth aria-labelledby="deploy-commit-title">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (valid) onDeploy(value.toLowerCase());
        }}
      >
        <DialogTitle id="deploy-commit-title">Deploy a commit</DialogTitle>
        <DialogContent>
          <DialogContentText sx={{ mb: 2 }}>
            Build and deploy this commit of {app.branch}&apos;s repository. The app is then pinned
            to it: pushes and the git poll won&apos;t redeploy it until you redeploy the head
            of {app.branch}.
          </DialogContentText>
          <TextField
            autoFocus
            fullWidth
            size="small"
            label="Commit"
            placeholder="40-character commit id"
            value={commit}
            onChange={(e) => setCommit(e.target.value)}
            error={invalid}
            helperText={invalid ? "a full 40-character commit id" : " "}
            slotProps={{ htmlInput: { spellCheck: false, style: { fontFamily: mono } } }}
          />
        </DialogContent>
        <DialogActions>
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="contained" disabled={!valid}>
            Deploy
          </Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}

function Facts({ app }: Readonly<{ app: AppOut }>) {
  const quiet = { color: "text.secondary" } as const;
  const host = app.url.replace(/^https?:\/\//, "");
  return (
    <Stack
      direction="row"
      sx={{ flexWrap: "wrap", columnGap: 2.5, rowGap: 0.5, alignItems: "center", mb: 2 }}
      data-testid="app-facts"
    >
      {reachable(app) ? (
        <MuiLink
          href={app.url}
          target="_blank"
          rel="noreferrer"
          variant="body2"
          sx={{ fontFamily: mono, wordBreak: "break-all" }}
        >
          {host}
        </MuiLink>
      ) : (
        <Tooltip title="reachable once the app runs">
          <Typography variant="body2" sx={{ ...quiet, fontFamily: mono, wordBreak: "break-all" }}>
            {host}
          </Typography>
        </Tooltip>
      )}
      <Typography variant="body2" sx={quiet}>
        {typeLabel(app)}
      </Typography>
      {app.public ? (
        <Typography variant="body2" sx={quiet}>
          public
        </Typography>
      ) : (
        <Stack direction="row" spacing={0.5} sx={{ alignItems: "center" }}>
          <LockOutlinedIcon aria-hidden sx={{ fontSize: 16, color: "text.secondary" }} />
          <Typography variant="body2" sx={quiet}>
            private · {app.allowed_groups.length ? app.allowed_groups.join(", ") : "signed-in users"}
          </Typography>
        </Stack>
      )}
      <Typography variant="body2" sx={quiet}>
        {app.owner_groups.length ? `owned by ${app.owner_groups.join(", ")}` : "owned by admins"}
      </Typography>
    </Stack>
  );
}

function SecurityLabel({ highs }: Readonly<{ highs: number }>) {
  if (highs === 0) return "Security";
  return (
    <Stack direction="row" spacing={0.75} sx={{ alignItems: "center" }}>
      <span>Security</span>
      <Box
        component="span"
        data-testid="security-badge"
        sx={(theme) => ({
          px: 0.75,
          borderRadius: 1,
          fontSize: "0.75rem",
          fontWeight: 600,
          lineHeight: 1.6,
          bgcolor: "rgba(var(--mui-palette-warning-mainChannel) / 0.16)",
          color: (theme.vars ?? theme).palette.warning.dark,
          ...theme.applyStyles("dark", { color: (theme.vars ?? theme).palette.warning.light }),
        })}
      >
        {highs} high
      </Box>
    </Stack>
  );
}

function AppDetail() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const { data: app, error, isLoading, mutate } = useApp(id);
  const { data: me } = useMe();
  const [snack, setSnack] = useState("");
  const [cloning, setCloning] = useState(false);
  const [deployingCommit, setDeployingCommit] = useState(false);
  const [menuAnchor, setMenuAnchor] = useState<HTMLElement | null>(null);
  const readOnly = me?.role === "viewer";
  const tabs: readonly TabName[] = readOnly ? VIEWER_TABS : ALL_TABS;

  const act = async (fn: () => Promise<unknown>, msg: string) => {
    setMenuAnchor(null);
    try {
      await fn();
      setSnack(msg);
      mutate();
    } catch (e) {
      setSnack(e instanceof Error ? e.message : String(e));
    }
  };
  const refreshWith = (message: string) => {
    setSnack(message);
    mutate();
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
  const visibleTabs = app.app_type === "static" ? tabs.filter((t) => t !== "Secrets") : tabs;
  // the tab is in the URL, so other screens can link to it; an unknown tab,
  // or one this user can't see, is the overview
  const requested = searchParams.get("tab")?.toLowerCase();
  const tabIndex = Math.max(0, visibleTabs.findIndex((t) => tabParam(t) === requested));
  const tab = visibleTabs[tabIndex];
  const setTab = (i: number) => {
    const params = new URLSearchParams(searchParams.toString());
    if (i === 0) params.delete("tab");
    else params.set("tab", tabParam(visibleTabs[i]));
    const query = params.toString();
    router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
  };

  const canOpen = reachable(app);
  const scanBusy = app.latest_scan?.status === "pending" || app.latest_scan?.status === "running";

  return (
    <>
      <Breadcrumbs aria-label="breadcrumb" sx={{ mb: 1.5 }}>
        <MuiLink component={Link} href="/" color="text.secondary" underline="hover">
          Apps
        </MuiLink>
        <Typography color="text.primary" aria-current="page">
          {app.slug}
        </Typography>
      </Breadcrumbs>

      <Stack
        direction={{ xs: "column", sm: "row" }}
        spacing={1.5}
        sx={{ alignItems: { xs: "flex-start", sm: "center" }, mb: 0.75 }}
      >
        <Stack
          direction="row"
          useFlexGap
          sx={{ alignItems: "center", minWidth: 0, flexWrap: "wrap", columnGap: 1.5, rowGap: 1 }}
        >
          <Typography variant="h4" component="h1" sx={{ fontWeight: 700, wordBreak: "break-word" }}>
            {app.slug}
          </Typography>
          <StateChip state={app.state} testId="app-state" />
        </Stack>
        <Box sx={{ flexGrow: 1 }} />
        <Stack direction="row" useFlexGap sx={{ alignItems: "center", flexWrap: "wrap", gap: 1 }}>
          {canOpen && (
            <Button
              variant="contained"
              startIcon={<LaunchIcon />}
              component="a"
              href={app.url}
              target="_blank"
              rel="noreferrer"
            >
              Open app
            </Button>
          )}
          {!readOnly && (
            <>
              {app.state === "sleeping" && (
                <Button
                  variant="outlined"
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
                  variant="outlined"
                  startIcon={<ReplayIcon />}
                  onClick={() => act(() => deployApp(app.id), "redeploy scheduled")}
                >
                  Redeploy
                </Button>
              </Tooltip>
              <Tooltip title="More actions">
                <IconButton
                  aria-label="More actions"
                  aria-haspopup="menu"
                  aria-expanded={menuAnchor ? "true" : undefined}
                  aria-controls={menuAnchor ? "app-actions-menu" : undefined}
                  onClick={(e) => setMenuAnchor(e.currentTarget)}
                  sx={{ border: 1, borderColor: "divider", borderRadius: 1, p: "5px" }}
                >
                  <MoreHorizIcon />
                </IconButton>
              </Tooltip>
              <Menu
                id="app-actions-menu"
                anchorEl={menuAnchor}
                open={!!menuAnchor}
                onClose={() => setMenuAnchor(null)}
                anchorOrigin={{ vertical: "bottom", horizontal: "right" }}
                transformOrigin={{ vertical: "top", horizontal: "right" }}
              >
                <MenuItem
                  disabled={!["running", "deploy_failed"].includes(app.state)}
                  onClick={() => act(() => rebootApp(app.id), "reboot scheduled")}
                >
                  <ListItemIcon>
                    <RestartAltIcon fontSize="small" />
                  </ListItemIcon>
                  <ListItemText>Reboot</ListItemText>
                </MenuItem>
                <MenuItem
                  disabled={!app.current_build_id || scanBusy}
                  onClick={() => act(() => requestScan(app.id), "scan scheduled")}
                >
                  <ListItemIcon>
                    <SecurityIcon fontSize="small" />
                  </ListItemIcon>
                  <ListItemText>Rescan</ListItemText>
                </MenuItem>
                <MenuItem
                  disabled={app.state === "building" || app.state === "deleting"}
                  onClick={() => {
                    setMenuAnchor(null);
                    setDeployingCommit(true);
                  }}
                >
                  <ListItemIcon>
                    <CommitIcon fontSize="small" />
                  </ListItemIcon>
                  <ListItemText>Deploy a commit…</ListItemText>
                </MenuItem>
                <MenuItem
                  onClick={() => {
                    setMenuAnchor(null);
                    setCloning(true);
                  }}
                >
                  <ListItemIcon>
                    <ContentCopyIcon fontSize="small" />
                  </ListItemIcon>
                  <ListItemText secondary="how an app changes type">Clone</ListItemText>
                </MenuItem>
              </Menu>
            </>
          )}
        </Stack>
      </Stack>

      <Facts app={app} />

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
        value={tabIndex}
        onChange={(_, v: number) => setTab(v)}
        variant="scrollable"
        scrollButtons="auto"
        allowScrollButtonsMobile
        sx={{ borderBottom: 1, borderColor: "divider", mb: 3 }}
      >
        {visibleTabs.map((t) => (
          <Tab
            key={t}
            label={t === "Security" ? <SecurityLabel highs={highFindings(app)} /> : t}
          />
        ))}
      </Tabs>

      {tab === "Overview" && (
        <OverviewTab app={app} readOnly={readOnly} onRolledBack={refreshWith} />
      )}
      {tab === "Metrics" && <MetricsTab appId={app.id} />}
      {tab === "Analytics" && <AnalyticsTab appId={app.id} />}
      {tab === "Logs" && <LogsTab appId={app.id} />}
      {tab === "Builds" && <BuildsTab app={app} readOnly={readOnly} onRolledBack={refreshWith} />}
      {tab === "Security" && <SecurityTab appId={app.id} />}
      {tab === "Secrets" && (
        <SecretsTab
          appId={app.id}
          appType={app.app_type}
          onSaved={() => setSnack("secrets saved — app restarting")}
        />
      )}
      {tab === "Sharing" && <SharingTab app={app} onSaved={() => refreshWith("sharing updated")} />}
      {tab === "Settings" && <SettingsTab app={app} onSaved={refreshWith} />}

      {/* mounted per opening: the form starts from the app as it is then */}
      {cloning && <CreateAppDialog open source={app} onClose={() => setCloning(false)} />}
      {deployingCommit && (
        <DeployCommitDialog
          app={app}
          onClose={() => setDeployingCommit(false)}
          onDeploy={(commit) => {
            setDeployingCommit(false);
            void act(() => deployApp(app.id, commit), `deploy of commit ${commit.slice(0, 12)} scheduled`);
          }}
        />
      )}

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

export default function AppDetailPage() {
  // useSearchParams (the tab) wants a Suspense boundary
  return (
    <Suspense fallback={<Skeleton variant="rounded" height={320} />}>
      <AppDetail />
    </Suspense>
  );
}
