"use client";

import AddIcon from "@mui/icons-material/Add";
import DeleteOutlineIcon from "@mui/icons-material/DeleteOutlineOutlined";
import Alert from "@mui/material/Alert";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Card from "@mui/material/Card";
import Chip from "@mui/material/Chip";
import IconButton from "@mui/material/IconButton";
import Skeleton from "@mui/material/Skeleton";
import Snackbar from "@mui/material/Snackbar";
import Stack from "@mui/material/Stack";
import Table from "@mui/material/Table";
import TableBody from "@mui/material/TableBody";
import TableCell from "@mui/material/TableCell";
import TableContainer from "@mui/material/TableContainer";
import TableHead from "@mui/material/TableHead";
import TableRow from "@mui/material/TableRow";
import Tooltip from "@mui/material/Tooltip";
import Typography from "@mui/material/Typography";
import Link from "next/link";
import { useState } from "react";
import ConfirmDialog from "@/components/ConfirmDialog";
import CreateCredentialDialog from "@/components/CreateCredentialDialog";
import { deleteGitCredential, useApps, useGitCredentials, useMe } from "@/lib/api";
import { fmtAgo } from "@/lib/format";
import { KIND_LABELS, mayDeleteCredential, scopeSummary } from "@/lib/gitcred";
import type { GitCredentialOut } from "@/lib/types";
import { mono } from "@/theme";

function UsedBy({ slugs, ids }: Readonly<{ slugs: string[]; ids: Map<string, string> }>) {
  if (slugs.length === 0)
    return (
      <Typography variant="body2" color="text.secondary">
        —
      </Typography>
    );
  return (
    <Stack direction="row" spacing={0.5} sx={{ flexWrap: "wrap", rowGap: 0.5 }}>
      {slugs.map((slug) => {
        const id = ids.get(slug);
        return id ? (
          <Chip key={slug} size="small" variant="outlined" label={slug} clickable component={Link} href={`/apps/${id}`} />
        ) : (
          <Chip key={slug} size="small" variant="outlined" label={slug} />
        );
      })}
    </Stack>
  );
}

function DeleteButton({
  credential,
  onDelete,
}: Readonly<{ credential: GitCredentialOut; onDelete: () => void }>) {
  const used = credential.apps.length;
  if (used > 0)
    return (
      <Tooltip title={`Used by ${used} app${used === 1 ? "" : "s"}: change their repository access first`}>
        {/* a disabled button fires no events: the span carries the tooltip */}
        <span>
          <IconButton size="small" disabled aria-label={`delete ${credential.name}`}>
            <DeleteOutlineIcon fontSize="small" />
          </IconButton>
        </span>
      </Tooltip>
    );
  return (
    <Tooltip title="Delete">
      <IconButton size="small" onClick={onDelete} aria-label={`delete ${credential.name}`}>
        <DeleteOutlineIcon fontSize="small" />
      </IconButton>
    </Tooltip>
  );
}

// Git credentials (issue #356): the ones you can see, never their secret.
export default function CredentialsPage() {
  const { data: me } = useMe();
  const { data: credentials, error, isLoading, mutate } = useGitCredentials();
  const { data: apps } = useApps();
  const [createOpen, setCreateOpen] = useState(false);
  const [toDelete, setToDelete] = useState<GitCredentialOut | null>(null);
  const [snack, setSnack] = useState("");
  const appIds = new Map((apps ?? []).map((a) => [a.slug, a.id]));
  const canCreate = me?.can_create ?? false;

  const remove = async () => {
    if (!toDelete) return;
    try {
      await deleteGitCredential(toDelete.id);
      setSnack(`Deleted "${toDelete.name}"`);
      mutate();
    } catch (e) {
      setSnack(e instanceof Error ? e.message : String(e));
    } finally {
      setToDelete(null);
    }
  };

  let body;
  if (isLoading) {
    body = <Skeleton variant="rounded" height={200} />;
  } else if (!credentials || credentials.length === 0) {
    body = (
      <Stack spacing={1} sx={{ alignItems: "center", py: 8, color: "text.secondary", textAlign: "center" }}>
        <Typography>No git credentials yet.</Typography>
        <Typography variant="body2" sx={{ maxWidth: 480 }}>
          Create one here to share it with your groups&apos; apps, or give a single app its own from
          its New app dialog or Settings → Repository access.
        </Typography>
        {canCreate && (
          <Button size="small" startIcon={<AddIcon />} onClick={() => setCreateOpen(true)}>
            Create a credential
          </Button>
        )}
      </Stack>
    );
  } else {
    body = (
      <TableContainer component={Card}>
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>Name</TableCell>
              <TableCell>Host</TableCell>
              <TableCell>Who can use it</TableCell>
              <TableCell>Used by</TableCell>
              <TableCell>Created by</TableCell>
              <TableCell>Last used</TableCell>
              <TableCell align="right" />
            </TableRow>
          </TableHead>
          <TableBody>
            {credentials.map((c) => (
              <TableRow key={c.id} hover>
                <TableCell>
                  <Typography variant="body2" sx={{ fontWeight: 600 }}>
                    {c.name}
                  </Typography>
                  <Typography variant="caption" color="text.secondary">
                    {KIND_LABELS[c.kind]}
                    {c.username ? ` · ${c.username}` : ""}
                  </Typography>
                </TableCell>
                <TableCell>
                  <Typography variant="body2" sx={{ fontFamily: mono, fontSize: "0.8rem" }}>
                    {c.host}
                  </Typography>
                </TableCell>
                <TableCell>
                  <Typography variant="body2">{scopeSummary(c)}</Typography>
                </TableCell>
                <TableCell>
                  <UsedBy slugs={c.apps} ids={appIds} />
                </TableCell>
                <TableCell>
                  <Typography variant="body2" color="text.secondary">
                    {c.created_by}
                  </Typography>
                </TableCell>
                <TableCell>
                  {c.last_used_at ? (
                    <Tooltip title={new Date(c.last_used_at).toLocaleString()}>
                      <Typography variant="body2" color="text.secondary">
                        {fmtAgo(c.last_used_at)}
                      </Typography>
                    </Tooltip>
                  ) : (
                    <Typography variant="body2" color="text.secondary">
                      never
                    </Typography>
                  )}
                </TableCell>
                <TableCell align="right">
                  {mayDeleteCredential(me, c) && <DeleteButton credential={c} onDelete={() => setToDelete(c)} />}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
    );
  }

  return (
    <>
      <Stack direction="row" spacing={2} sx={{ alignItems: "flex-start", mb: 2 }}>
        <Box>
          <Typography variant="h5">Git credentials</Typography>
          <Typography variant="body2" color="text.secondary">
            Access to private repositories: HTTPS tokens and SSH deploy keys. Apps use one through
            their Repository access; its secret is never shown again.
          </Typography>
        </Box>
        <Box sx={{ flexGrow: 1 }} />
        {canCreate && (
          <Button
            variant="contained"
            startIcon={<AddIcon />}
            onClick={() => setCreateOpen(true)}
            sx={{ flexShrink: 0 }}
          >
            New credential
          </Button>
        )}
      </Stack>

      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          control plane unreachable: {String(error.message ?? error)}
        </Alert>
      )}
      {body}

      <CreateCredentialDialog
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        onCreated={(c) => {
          setSnack(`Created "${c.name}"`);
          mutate();
        }}
      />
      <ConfirmDialog
        open={!!toDelete}
        title="Delete git credential"
        text={`Delete "${toDelete?.name}"? If it may have leaked, revoke it at the git host too: deleting it here doesn't.`}
        confirmLabel="Delete"
        onClose={() => setToDelete(null)}
        onConfirm={remove}
      />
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
