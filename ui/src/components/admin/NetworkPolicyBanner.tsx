import Alert from "@mui/material/Alert";
import AlertTitle from "@mui/material/AlertTitle";
import Typography from "@mui/material/Typography";
import type { NetworkPolicyCheckOut } from "@/lib/types";

// The NetworkPolicy self-check (docs/ADMIN.md, "Network policies"), from
// GET /api/v1/admin/overview. Shown only when there's something to act on:
// isolation known not to be enforced, or the check unable to run. The
// message comes from the API, so the console and the log say the same thing.
const TITLES: Partial<Record<NetworkPolicyCheckOut["status"], string>> = {
  not_enforced: "Tenant isolation is not enforced",
  disabled: "Tenant isolation is not enforced",
  error: "NetworkPolicy check failed",
};

export default function NetworkPolicyBanner({
  check,
}: Readonly<{ check: NetworkPolicyCheckOut | null | undefined }>) {
  const title = check ? TITLES[check.status] : undefined;
  if (!check || !title) return null;
  return (
    <Alert
      severity={check.status === "error" ? "warning" : "error"}
      sx={{ mb: 2 }}
      data-testid="network-policy-banner"
    >
      <AlertTitle>{title}</AlertTitle>
      {check.message}
      {check.detail && (
        <Typography variant="body2" sx={{ mt: 0.5, fontFamily: "monospace", opacity: 0.8 }}>
          {check.detail}
        </Typography>
      )}
    </Alert>
  );
}
