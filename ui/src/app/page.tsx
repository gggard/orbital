"use client";

import AddIcon from "@mui/icons-material/Add";
import TableRowsOutlinedIcon from "@mui/icons-material/TableRowsOutlined";
import ViewModuleOutlinedIcon from "@mui/icons-material/ViewModuleOutlined";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Skeleton from "@mui/material/Skeleton";
import Snackbar from "@mui/material/Snackbar";
import Stack from "@mui/material/Stack";
import ToggleButton from "@mui/material/ToggleButton";
import ToggleButtonGroup from "@mui/material/ToggleButtonGroup";
import Tooltip from "@mui/material/Tooltip";
import Typography from "@mui/material/Typography";
import { useId, useMemo, useState, type ReactNode } from "react";
import ActivityRail from "@/components/ActivityRail";
import AppCard from "@/components/AppCard";
import AppsFilterBar, { applyFilter } from "@/components/AppsFilterBar";
import AppsTable from "@/components/AppsTable";
import AttentionCard from "@/components/AttentionCard";
import CreateAppDialog from "@/components/CreateAppDialog";
import NetworkPolicyBanner from "@/components/admin/NetworkPolicyBanner";
import Logo from "@/components/Logo";
import { useAdminOverview, useApps, useMe } from "@/lib/api";
import {
  CATEGORY_LABEL,
  CATEGORY_OF,
  countByCategory,
  DEFAULT_QUERY,
  METRIC_SORTS,
  needsAttention,
  SORT_LABEL,
  sortApps,
  statesOf,
  useOverviewQuery,
  type SortKey,
  type View,
} from "@/lib/appsOverview";
import { fmtCpu, fmtMem } from "@/lib/format";
import type { AdminAppOut } from "@/lib/types";

/** Past this many building apps on screen, their cards stop reading their
 * build logs for the stage markers (one request each, every 4 s). */
export const MAX_FOLLOWED_BUILDS = 6;

// cards as wide as fits: 3 per row on a laptop, 2 on a tablet (or beside
// the activity rail), 1 on a phone
const COMPACT_GRID = {
  display: "grid",
  gap: 2,
  gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 300px), 1fr))",
} as const;
const ATTENTION_GRID = {
  display: "grid",
  gap: 2,
  gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 400px), 1fr))",
} as const;

function Section({
  title,
  count,
  children,
}: {
  readonly title: string;
  readonly count: number;
  readonly children: ReactNode;
}) {
  const id = useId();
  return (
    <Box component="section" aria-labelledby={id} sx={{ mb: 4 }}>
      <Typography
        id={id}
        component="h2"
        variant="overline"
        sx={{ display: "block", color: "text.secondary", fontWeight: 650, letterSpacing: "0.08em", mb: 1 }}
      >
        {title} · {count}
      </Typography>
      {children}
    </Box>
  );
}

export function AppsListBody({
  loading,
  allApps,
  filteredApps,
  canCreate,
  view,
  sort = "attention",
  readOnly,
  showMetrics = false,
  onCreate,
  onClearFilters,
  onAction,
}: Readonly<{
  loading: boolean;
  allApps: AdminAppOut[];
  filteredApps: AdminAppOut[];
  canCreate: boolean;
  view: View;
  sort?: SortKey;
  readOnly: boolean;
  showMetrics?: boolean;
  onCreate: () => void;
  onClearFilters: () => void;
  onAction: (msg: string) => void;
}>) {
  const sorted = useMemo(() => sortApps(filteredApps, sort), [filteredApps, sort]);

  if (loading) {
    return (
      <Box sx={COMPACT_GRID}>
        {[0, 1, 2].map((i) => (
          <Skeleton key={i} variant="rounded" height={140} />
        ))}
      </Box>
    );
  }

  if (allApps.length === 0) {
    return (
      <Stack spacing={2} sx={{ alignItems: "center", py: 10, color: "text.secondary" }}>
        <Box sx={{ opacity: 0.55 }}>
          <Logo size={64} variant="tile" />
        </Box>
        <Typography>
          {canCreate
            ? "No apps yet — deploy your first Streamlit app, Python web app or static site from a git repository."
            : "No apps are shared with your groups yet."}
        </Typography>
        {canCreate && (
          <Button variant="outlined" startIcon={<AddIcon />} onClick={onCreate}>
            Deploy your first app
          </Button>
        )}
      </Stack>
    );
  }

  if (filteredApps.length === 0) {
    return (
      <Stack spacing={1} sx={{ alignItems: "center", py: 8, color: "text.secondary" }}>
        <Typography>No apps match these filters.</Typography>
        <Button size="small" onClick={onClearFilters}>
          Clear filters
        </Button>
      </Stack>
    );
  }

  if (view === "table") {
    return <AppsTable apps={sorted} />;
  }

  const attention = sorted.filter((a) => needsAttention(a.state));
  const rest = sorted.filter((a) => !needsAttention(a.state));
  const followLog = attention.filter((a) => a.state === "building").length <= MAX_FOLLOWED_BUILDS;
  // "needs attention first": the rest by state; any other sort: one list
  const groups: { title: string; apps: AdminAppOut[] }[] =
    sort === "attention"
      ? (["running", "sleeping"] as const).map((c) => ({
          title: CATEGORY_LABEL[c],
          apps: rest.filter((a) => CATEGORY_OF[a.state] === c),
        }))
      : [{ title: "Running and sleeping", apps: rest }];

  return (
    <>
      {attention.length > 0 && (
        <Section title="Needs attention" count={attention.length}>
          <Box sx={ATTENTION_GRID}>
            {attention.map((app) => (
              <AttentionCard
                key={app.id}
                app={app}
                readOnly={readOnly}
                followLog={followLog}
                onAction={onAction}
              />
            ))}
          </Box>
        </Section>
      )}
      {groups
        .filter((g) => g.apps.length > 0)
        .map((g) => (
          <Section key={g.title} title={g.title} count={g.apps.length}>
            <Box sx={COMPACT_GRID}>
              {g.apps.map((app) => (
                <AppCard key={app.id} app={app} showMetrics={showMetrics} />
              ))}
            </Box>
          </Section>
        ))}
    </>
  );
}

/** The apps beside the activity rail on wide screens only: next to it on a
 * laptop, the table's last columns needed a sideways scroll. */
export const APPS_AND_ACTIVITY_LAYOUT = {
  display: "grid",
  gridTemplateColumns: { xs: "1fr", xl: "1fr 300px" },
  gap: 3,
  alignItems: "start",
} as const;

/** "7 apps · fleet using 700m CPU and 1.17 GiB memory" (the figures: admins). */
export function fleetSummary(count: number, totals: { cpu: number; mem: number } | null): string {
  const apps = `${count} app${count === 1 ? "" : "s"}`;
  if (!totals) return apps;
  return `${apps} · fleet using ${fmtCpu(totals.cpu)} CPU and ${fmtMem(totals.mem)} memory`;
}

export default function AppsOverview() {
  const { data: apps, error, isLoading } = useApps();
  const { data: me } = useMe();
  const isAdmin = me?.role === "admin";
  const { data: overview } = useAdminOverview(isAdmin);
  const [createOpen, setCreateOpen] = useState(false);
  const [snack, setSnack] = useState("");
  const [query, update] = useOverviewQuery();
  const canCreate = me?.can_create ?? false;
  const readOnly = me?.role === "viewer";

  // The search field types into local state and replaces the URL's entry
  // (no history entry per keystroke); back/forward bring the URL's back.
  const [search, setSearch] = useState(query.search);
  const [urlSearch, setUrlSearch] = useState(query.search);
  if (query.search !== urlSearch) {
    setUrlSearch(query.search);
    setSearch(query.search);
  }

  // Admins get every app with live CPU/mem from GET /api/v1/admin/overview;
  // everyone else gets the same shape built from their own visible apps, with
  // the CPU/mem fields null (no bulk metrics endpoint outside the admin
  // role) — both views (cards and table) render from this single list.
  const waitingForAdminData = isAdmin && !overview;
  const allApps: AdminAppOut[] = useMemo(
    () =>
      isAdmin && overview
        ? overview.apps
        : (apps ?? []).map((a) => ({
            ...a,
            cpu: null,
            mem: null,
            restarts: null,
            cpu_series: [],
            mem_series: [],
          })),
    [isAdmin, overview, apps],
  );

  const sortOptions = (Object.keys(SORT_LABEL) as SortKey[]).filter(
    (s) => isAdmin || !METRIC_SORTS.includes(s),
  );
  const sort = sortOptions.includes(query.sort) ? query.sort : "attention";
  // the state counts follow the other filters, so a count is what a click shows
  const otherFilters = { search, states: [], owners: query.owners, tags: query.tags };
  const matching = applyFilter(allApps, otherFilters);
  const counts = countByCategory(matching);
  const filteredApps = query.category
    ? applyFilter(matching, { ...otherFilters, states: statesOf(query.category) })
    : matching;

  return (
    <>
      <Stack direction="row" spacing={2} sx={{ alignItems: "flex-start", mb: 2.5 }}>
        <Box sx={{ minWidth: 0 }}>
          <Typography variant="h5" component="h1">
            Apps
          </Typography>
          {!isLoading && !waitingForAdminData && (
            <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
              {fleetSummary(allApps.length, isAdmin && overview ? overview.totals : null)}
            </Typography>
          )}
        </Box>
        <Box sx={{ flexGrow: 1 }} />
        <ToggleButtonGroup
          size="small"
          exclusive
          value={query.view}
          onChange={(_, v: View | null) => v && update({ view: v })}
          aria-label="apps view"
        >
          <ToggleButton value="cards" aria-label="cards">
            <Tooltip title="Cards">
              <ViewModuleOutlinedIcon fontSize="small" />
            </Tooltip>
          </ToggleButton>
          <ToggleButton value="table" aria-label="table">
            <Tooltip title="Table">
              <TableRowsOutlinedIcon fontSize="small" />
            </Tooltip>
          </ToggleButton>
        </ToggleButtonGroup>
        {canCreate && (
          <Button
            variant="contained"
            startIcon={<AddIcon />}
            onClick={() => setCreateOpen(true)}
            sx={{ whiteSpace: "nowrap", flexShrink: 0 }}
          >
            New app
          </Button>
        )}
      </Stack>

      {isAdmin && <NetworkPolicyBanner check={overview?.network_policy} />}

      <AppsFilterBar
        apps={allApps}
        search={search}
        onSearch={(s) => {
          setSearch(s);
          update({ search: s }, { replace: true });
        }}
        counts={counts}
        category={query.category}
        onCategory={(category) => update({ category })}
        owners={query.owners}
        onOwners={(owners) => update({ owners })}
        tags={query.tags}
        onTags={(tags) => update({ tags })}
        sort={sort}
        sortOptions={sortOptions}
        onSort={(s) => update({ sort: s })}
      />

      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          control plane unreachable: {String(error.message ?? error)}
        </Alert>
      )}

      <Box sx={isAdmin ? APPS_AND_ACTIVITY_LAYOUT : undefined}>
        <Box sx={{ minWidth: 0 }}>
          <AppsListBody
            loading={isLoading || waitingForAdminData}
            allApps={allApps}
            filteredApps={filteredApps}
            canCreate={canCreate}
            view={query.view}
            sort={sort}
            readOnly={readOnly}
            showMetrics={isAdmin}
            onCreate={() => setCreateOpen(true)}
            onClearFilters={() => {
              setSearch("");
              update({ ...DEFAULT_QUERY, sort: query.sort, view: query.view });
            }}
            onAction={setSnack}
          />
        </Box>
        <ActivityRail enabled={isAdmin} />
      </Box>

      <CreateAppDialog open={createOpen} onClose={() => setCreateOpen(false)} />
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
