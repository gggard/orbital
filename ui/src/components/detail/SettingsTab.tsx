"use client";

import Box from "@mui/material/Box";
import { useState } from "react";
import ConfirmDialog from "@/components/ConfirmDialog";
import { patchApp, useMe } from "@/lib/api";
import { withRepositoryAccess } from "@/lib/gitcred";
import type { AppOut } from "@/lib/types";
import DangerZone from "./settings/DangerZone";
import DeploysSection from "./settings/DeploysSection";
import {
  type FieldErrors,
  type SectionId,
  type SettingsValues,
  FIELDS,
  accessRepoUrl,
  changedFields,
  clientErrors,
  errorFields,
  patchBody,
  saveEffect,
  savedMessage,
  valuesFor,
} from "./settings/form";
import RuntimeSection from "./settings/RuntimeSection";
import SectionNav from "./settings/SectionNav";
import type { SectionProps } from "./settings/sectionProps";
import SourceSection from "./settings/SourceSection";
import TagsSection from "./settings/TagsSection";
import UnsavedChangesBar from "./settings/UnsavedChangesBar";
import { useLeaveGuard } from "./settings/useLeaveGuard";

const EDITOR_SECTIONS: SectionId[] = ["source", "deploys", "runtime", "tags", "danger"];
const VIEWER_SECTIONS: SectionId[] = ["source", "deploys", "runtime", "tags"];

/**
 * The app's settings (issue #405): sections with a sticky nav, and one
 * "unsaved changes" bar that saves every changed field in one PATCH.
 *
 * The form holds the user's edits only, over the app as the API last sent it
 * (`app`, refreshed by the page's polling, or the PATCH's answer), so a field
 * nobody touched follows the app. Leaving with unsaved changes asks first
 * (useLeaveGuard: page unload, in-app links, the page's tabs).
 */
export default function SettingsTab({
  app: appProp,
  onSaved,
  readOnly: readOnlyProp,
}: Readonly<{
  app: AppOut;
  onSaved: (msg: string) => void;
  // viewers: read-only fields, no bar, no danger zone (default: from me.role)
  readOnly?: boolean;
}>) {
  const { data: me } = useMe();
  const readOnly = readOnlyProp ?? me?.role === "viewer";
  // the PATCH's answer, until the page's next copy of the app replaces it
  const [saved, setSaved] = useState<{ over: AppOut; app: AppOut } | null>(null);
  const app = saved?.over === appProp ? saved.app : appProp;

  const [edits, setEdits] = useState<Partial<SettingsValues>>({});
  const [apiErrors, setApiErrors] = useState<FieldErrors>({});
  const [barError, setBarError] = useState("");
  const [busy, setBusy] = useState(false);

  const values: SettingsValues = { ...valuesFor(app), ...edits };
  const changed = readOnly ? [] : changedFields(app, values);
  const effect = saveEffect(changed);
  const checks = clientErrors(app, values, me);
  // an incomplete new credential isn't an error to show while it's typed
  const { access: accessIncomplete, ...shownChecks } = checks;
  const errors: FieldErrors = { ...shownChecks, ...apiErrors };
  const blockedLabels = Object.keys(checks).map((k) => FIELDS[k as keyof SettingsValues].label);
  let blocked = "";
  if (accessIncomplete) blocked = "Complete the new credential (Source › Repository access) to save.";
  else if (blockedLabels.length) blocked = `Fix ${blockedLabels.join(", ")} to save.`;

  const set: SectionProps["set"] = (key, value) => {
    if (readOnly) return;
    setEdits((e) => ({ ...e, [key]: value }));
    setApiErrors((errs) => {
      const rest = { ...errs };
      delete rest[key];
      return rest;
    });
    setBarError("");
  };
  const discard = () => {
    setEdits({});
    setApiErrors({});
    setBarError("");
  };
  const leave = useLeaveGuard(changed.length > 0, discard);

  const save = async () => {
    setBusy(true);
    setApiErrors({});
    setBarError("");
    try {
      const body = patchBody(app, values, changed);
      const result = changed.includes("access")
        ? // a new credential is created first, and dropped again if the PATCH fails
          await withRepositoryAccess(values.access, accessRepoUrl(app, values), me?.groups ?? [], (id) =>
            patchApp(app.id, { ...body, git_credential_id: id }),
          )
        : await patchApp(app.id, body);
      const answer = result && typeof result === "object" && "id" in result ? (result as AppOut) : undefined;
      if (answer) setSaved({ over: appProp, app: answer });
      setEdits({});
      onSaved(savedMessage(effect, answer));
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e);
      const fields = errorFields(message, changed);
      if (fields) {
        setApiErrors(fields);
        setBarError(`see ${Object.keys(fields).map((k) => FIELDS[k as keyof SettingsValues].label).join(", ")}`);
      } else setBarError(message);
    } finally {
      setBusy(false);
    }
  };

  const props: SectionProps = { app, me, values, set, errors, readOnly };
  const sections = readOnly ? VIEWER_SECTIONS : EDITOR_SECTIONS;

  return (
    <Box
      sx={{
        display: "grid",
        gridTemplateColumns: { xs: "1fr", md: "180px 1fr" },
        columnGap: 4,
        // room for the bar under the last section
        pb: changed.length ? 12 : 0,
      }}
    >
      <SectionNav ids={sections} />
      <Box sx={{ minWidth: 0 }}>
        <SourceSection {...props} />
        <DeploysSection {...props} onSaved={onSaved} />
        <RuntimeSection {...props} />
        <TagsSection {...props} />
        {!readOnly && <DangerZone app={app} />}
      </Box>
      {!readOnly && (
        <UnsavedChangesBar
          changed={changed}
          effect={effect}
          blocked={blocked}
          error={barError}
          busy={busy}
          onSave={save}
          onDiscard={discard}
        />
      )}
      <ConfirmDialog
        open={leave.open}
        title="Discard unsaved changes?"
        text={`Your changes to ${changed.map((k) => FIELDS[k].label).join(", ")} aren't saved.`}
        confirmLabel="Discard changes"
        onClose={leave.cancel}
        onConfirm={leave.confirm}
      />
    </Box>
  );
}
