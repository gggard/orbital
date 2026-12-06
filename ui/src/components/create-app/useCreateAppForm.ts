"use client";

// The New app dialog's state (issue #406): what the user entered, what the
// repository check found, the values the form derives from both, and the
// submit. The dialog's sections render from it.
import { useRouter } from "next/navigation";
import { type KeyboardEvent, useState } from "react";
import {
  type AppFields,
  type Found,
  accessSummaryFor,
  blockerFor,
  credentialIdFor,
  credentialNameFor,
  deployApp,
  dialogTexts,
  effectiveValues,
  fieldChecks,
  formToml,
  initialForm,
  inspectRequest,
  isSubmitKey,
  moreSummary,
} from "@/components/create-app/form";
import { SLUG_RE, appUrlFor, isRepoUrl } from "@/components/create-app/repo";
import { useRepoInspection } from "@/components/create-app/useRepoInspection";
import { useApps, useGitCredentials, useMe } from "@/lib/api";
import { type RepositoryAccessChoice, choiceComplete, withRepositoryAccess } from "@/lib/gitcred";
import type { AppOut, AppType } from "@/lib/types";

// What the user entered, and what they set themselves.
function useFormFields(source: AppOut | undefined) {
  const isClone = !!source;
  const initial = initialForm(source);
  const [repoUrl, setRepoUrl] = useState(initial.repoUrl);
  // check at once (after a paste, on blur), not after the typing pause
  const [urgent, setUrgent] = useState(false);
  // a field the user set is never overwritten by what's detected; a clone's
  // fields are the source's
  const [slug, setSlug] = useState("");
  const [slugEdited, setSlugEdited] = useState(isClone);
  const [branch, setBranch] = useState(initial.branch);
  const [branchEdited, setBranchEdited] = useState(isClone);
  const [appType, setAppType] = useState<AppType>(initial.appType);
  const [typeChosen, setTypeChosen] = useState(isClone);
  const [mainFile, setMainFile] = useState(initial.mainFile);
  const [mainFileEdited, setMainFileEdited] = useState(isClone);
  const [python, setPython] = useState(initial.python);
  const [buildCommand, setBuildCommand] = useState(initial.buildCommand);
  const [outputDir, setOutputDir] = useState(initial.outputDir);
  // python apps (issue #361): a framework template fills in the command
  const [startCommand, setStartCommand] = useState(initial.startCommand);
  const [healthPath, setHealthPath] = useState(initial.healthPath);
  const [isPublic, setIsPublic] = useState(initial.isPublic);
  const [groups, setGroups] = useState<string[]>(initial.groups);
  const [tags, setTags] = useState<string[]>(initial.tags);
  const [secrets, setSecrets] = useState("");
  // a clone copies the source's secrets, which the console doesn't show
  const [copySecrets, setCopySecrets] = useState(true);
  const [storage, setStorage] = useState(initial.storage);
  const [access, setAccess] = useState<RepositoryAccessChoice>(initial.access);
  return {
    isClone,
    pythonVersions: initial.pythonVersions,
    repoUrl,
    setRepoUrl,
    urgent,
    setUrgent,
    slug,
    setSlug,
    slugEdited,
    setSlugEdited,
    branch,
    setBranch,
    branchEdited,
    setBranchEdited,
    appType,
    setAppType,
    typeChosen,
    setTypeChosen,
    mainFile,
    setMainFile,
    mainFileEdited,
    setMainFileEdited,
    python,
    setPython,
    buildCommand,
    setBuildCommand,
    outputDir,
    setOutputDir,
    startCommand,
    setStartCommand,
    healthPath,
    setHealthPath,
    isPublic,
    setIsPublic,
    groups,
    setGroups,
    tags,
    setTags,
    secrets,
    setSecrets,
    copySecrets,
    setCopySecrets,
    storage,
    setStorage,
    access,
    setAccess,
  };
}

type FormFields = ReturnType<typeof useFormFields>;

// The dialog's own state: the summary rows (null: as the dialog decides;
// Repository access opens when the repository asks for a credential), the
// orbital.toml preview, the error and the submit in flight.
function useDialogState() {
  const [secretsOpen, setSecretsOpen] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const [accessOpen, setAccessOpen] = useState<boolean | null>(null);
  const [tomlOpen, setTomlOpen] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  return {
    secretsOpen,
    setSecretsOpen,
    moreOpen,
    setMoreOpen,
    accessOpen,
    setAccessOpen,
    tomlOpen,
    setTomlOpen,
    error,
    setError,
    busy,
    setBusy,
  };
}

// The repository check, run as the URL is typed (POST /repos/inspect).
function useRepoCheck(open: boolean, source: AppOut | undefined, f: FormFields) {
  const url = f.repoUrl.trim();
  const urlOk = isRepoUrl(url);
  // said once the user pauses (blur), not while they type
  const urlInvalid = url !== "" && !urlOk && f.urgent;
  const credentialId = credentialIdFor(f.access, source);
  const branch = f.branchEdited ? f.branch.trim() : "";
  const request = inspectRequest(url, urlOk && open, branch, credentialId);
  const inspection = useRepoInspection(request, f.urgent ? 0 : undefined);
  // the last result for this URL, kept while a newer check (another
  // credential, say) runs, so detected values don't flicker
  const [found, setFound] = useState<Found | null>(null);
  if (inspection.status === "done" && found?.result !== inspection.result)
    setFound({ repoUrl: url, result: inspection.result });
  const result = found?.repoUrl === url ? found.result : null;
  return { url, urlOk, urlInvalid, credentialId, inspection, result };
}

// The form's state and derived values for the New app (or Clone) dialog.
export function useCreateAppForm({
  open,
  onClose,
  source,
}: {
  open: boolean;
  onClose: () => void;
  source?: AppOut;
}) {
  const router = useRouter();
  const { data: me } = useMe();
  const { data: apps } = useApps();
  // not fetched while closed: the apps page keeps the dialog mounted, for viewers too
  const { data: credentials = [] } = useGitCredentials(open);
  const f = useFormFields(source);
  const ui = useDialogState();
  const repo = useRepoCheck(open, source, f);
  const v = effectiveValues(f, repo.url, repo.result);
  const checks = fieldChecks(v.type, f, me);
  const isStatic = v.type === "static";
  const slugOk = SLUG_RE.test(v.slug);
  const mayPublish = me?.can_publish ?? true;
  const effectivePublic = f.isPublic && mayPublish;
  const accessComplete = choiceComplete(f.access, f.repoUrl);
  const blocker = blockerFor({ ...repo, ...checks, slug: v.slug, slugOk, accessComplete });
  const canSubmit = !blocker && !ui.busy;
  const texts = dialogTexts(source);
  // the source's secrets go with a clone unless the user opts out; a static site has none
  const clonesSecrets = !!texts.secretsSource && f.copySecrets && !isStatic;
  const credentialName = credentialNameFor(f.access, credentials);
  const fields: AppFields = {
    ...f,
    slug: v.slug,
    url: repo.url,
    branch: v.branch,
    appType: v.type,
    mainFile: v.mainFile,
    isPublic: effectivePublic,
    storageSize: checks.storageSize,
  };

  const submit = () =>
    deployApp({
      fields,
      secrets: f.secrets,
      source,
      clonesSecrets,
      withAccess: (save) => withRepositoryAccess(f.access, f.repoUrl, me?.groups ?? [], save),
      setBusy: ui.setBusy,
      setError: ui.setError,
      onDone: (app) => {
        onClose();
        router.push(`/apps/${app.id}`);
      },
    });

  const onKeyDown = (e: KeyboardEvent) => {
    if (!isSubmitKey(e)) return;
    e.preventDefault();
    if (canSubmit) void submit();
  };

  return {
    ...f,
    ...ui,
    ...repo,
    ...checks,
    me,
    source,
    texts,
    detected: v.detected,
    needsCredential: v.needsCredential,
    effectiveSlug: v.slug,
    effectiveType: v.type,
    effectiveMainFile: v.mainFile,
    effectiveBranch: v.branch,
    isStatic,
    isPython: v.type === "python",
    slugOk,
    mayPublish,
    effectivePublic,
    accessComplete,
    blocker,
    canSubmit,
    clonesSecrets,
    servedAt: appUrlFor(v.slug || "<name>", source ?? apps?.[0]),
    moreSummary: moreSummary(v.branch, f.tags, checks),
    accessRow: accessSummaryFor({
      access: f.access,
      credentialName,
      source,
      accessComplete,
      needsCredential: v.needsCredential,
      reachable: !!repo.result?.reachable,
    }),
    toml: formToml(fields, credentialName),
    submit,
    onKeyDown,
  };
}

export type CreateAppForm = ReturnType<typeof useCreateAppForm>;
