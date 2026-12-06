"use client";

import Card from "@mui/material/Card";
import Chip from "@mui/material/Chip";
import Link from "@mui/material/Link";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import Box from "@mui/material/Box";
import TableCell from "@mui/material/TableCell";
import TableContainer from "@mui/material/TableContainer";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import Tooltip from "@mui/material/Tooltip";
import Typography from "@mui/material/Typography";
import NextLink from "next/link";
import AppTypeIcon from "@/components/AppTypeIcon";
import SeverityChip from "@/components/SeverityChip";
import StateChip from "@/components/StateChip";
import Time from "@/components/Time";
import { shortSha } from "@/lib/appsOverview";
import { fmtCpu, fmtMem } from "@/lib/format";
import type { AdminAppOut } from "@/lib/types";
import { mono } from "@/theme";

/**
 * Table alternative to the card grid. `cpu`/`mem`/`restarts` are only
 * populated for admins (from GET /api/v1/admin/overview); other roles pass
 * apps with those fields set to null and the columns render "—".
 * Deployed: the branch, the commit the app serves and when it was rolled
 * out (`current_commit`, `deployed_at`); a failed app's error is the state
 * chip's tooltip.
 */
export default function AppsTable({ apps }: { readonly apps: AdminAppOut[] }) {
  return (
    <TableContainer component={Card}>
      <Table size="small" stickyHeader>
        <TableHead>
          <TableRow>
            <TableCell padding="checkbox" />
            <TableCell>Slug</TableCell>
            <TableCell>State</TableCell>
            <TableCell>Owner groups</TableCell>
            <TableCell>Tags</TableCell>
            <TableCell>Vulnerabilities</TableCell>
            <TableCell align="right">CPU</TableCell>
            <TableCell align="right">Memory</TableCell>
            <TableCell align="right">Restarts</TableCell>
            <TableCell>Deployed</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {apps.map((app) => (
            <TableRow key={app.id} hover>
              <TableCell padding="checkbox">
                <AppTypeIcon appType={app.app_type} />
              </TableCell>
              <TableCell sx={{ whiteSpace: "nowrap" }}>
                {/* a long slug (up to 63 characters) mustn't widen the table */}
                <Link
                  component={NextLink}
                  href={`/apps/${app.id}`}
                  underline="hover"
                  title={app.slug}
                  sx={{ display: "inline-block", maxWidth: 220, overflow: "hidden", textOverflow: "ellipsis", verticalAlign: "bottom" }}
                >
                  {app.slug}
                </Link>
              </TableCell>
              <TableCell>
                <Tooltip title={app.error ?? ""}>
                  <span>
                    <StateChip state={app.state} />
                  </span>
                </Tooltip>
              </TableCell>
              <TableCell>
                <Typography variant="body2" color="text.secondary">
                  {app.owner_groups.join(", ") || "—"}
                </Typography>
              </TableCell>
              <TableCell>
                {app.tags.length > 0 ? (
                  <Stack direction="row" spacing={0.5} sx={{ flexWrap: "wrap", rowGap: 0.5 }}>
                    {app.tags.map((tag) => (
                      <Chip key={tag} size="small" variant="outlined" label={tag} />
                    ))}
                  </Stack>
                ) : (
                  <Typography variant="body2" color="text.secondary">
                    —
                  </Typography>
                )}
              </TableCell>
              <TableCell>
                <SeverityChip scan={app.latest_scan} />
              </TableCell>
              <TableCell align="right" sx={{ fontFamily: mono, whiteSpace: "nowrap" }}>
                {app.cpu === null ? "—" : fmtCpu(app.cpu)}
              </TableCell>
              <TableCell align="right" sx={{ fontFamily: mono, whiteSpace: "nowrap" }}>
                {app.mem === null ? "—" : fmtMem(app.mem)}
              </TableCell>
              <TableCell align="right" sx={{ fontFamily: mono, whiteSpace: "nowrap" }}>
                {app.restarts === null ? (
                  "—"
                ) : app.restarts > 0 ? (
                  <Tooltip title={`${app.restarts} container restart${app.restarts === 1 ? "" : "s"}`}>
                    <Typography component="span" color="warning" sx={{ fontFamily: mono }}>
                      {app.restarts}
                    </Typography>
                  </Tooltip>
                ) : (
                  app.restarts
                )}
              </TableCell>
              <TableCell>
                {/* breaks before the time rather than widen the table (a long
                    branch name, "12 min ago") */}
                <Typography variant="body2" color="text.secondary" sx={{ fontFamily: mono, fontSize: "0.8rem" }}>
                  <Box component="span" sx={{ whiteSpace: "nowrap" }}>
                    {app.branch}
                    {app.current_commit && ` · ${shortSha(app.current_commit)}`}
                  </Box>
                  {app.deployed_at && (
                    <>
                      {" · "}
                      <Box component="span" sx={{ whiteSpace: "nowrap" }}>
                        <Time value={app.deployed_at} />
                      </Box>
                    </>
                  )}
                </Typography>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  );
}
