"use client";

import FormControlLabel from "@mui/material/FormControlLabel";
import Stack from "@mui/material/Stack";
import Switch from "@mui/material/Switch";
import Typography from "@mui/material/Typography";
import ChoiceCards from "@/components/create-app/ChoiceCards";
import type { CreateAppForm } from "@/components/create-app/useCreateAppForm";
import GroupPicker from "@/components/GroupPicker";

// A clone's "copy the secrets" opt-out; a static clone takes none.
function CloneSecretsSwitch({
  slug,
  toStatic,
  checked,
  onChange,
}: Readonly<{
  slug: string;
  toStatic: boolean;
  checked: boolean;
  onChange: (checked: boolean) => void;
}>) {
  return (
    <FormControlLabel
      control={
        <Switch checked={checked} disabled={toStatic} onChange={(e) => onChange(e.target.checked)} />
      }
      label={
        <Typography variant="body2">
          {toStatic
            ? `A static site has no secrets: ${slug}'s aren't copied`
            : `Copy the secrets of ${slug}`}
        </Typography>
      }
    />
  );
}

// Who can open the app, and for a clone whether the source's secrets go with it.
export default function AudienceSection({ form }: Readonly<{ form: CreateAppForm }>) {
  const { mayPublish, effectivePublic } = form;
  const { secretsSource } = form.texts;
  return (
    <Stack spacing={1.5}>
      <ChoiceCards
        label="Who can open it"
        value={effectivePublic ? "public" : "groups"}
        columns={2}
        choices={[
          {
            value: "public",
            title: "Anyone with the link",
            description: mayPublish
              ? undefined
              : "Public sharing is restricted to specific groups on this platform",
            disabled: !mayPublish,
          },
          { value: "groups", title: "Only some groups" },
        ]}
        onChange={(v) => form.setIsPublic(v === "public")}
      />
      {!effectivePublic && (
        <GroupPicker
          value={form.groups}
          onChange={form.setGroups}
          label="Allowed groups"
          helperText="type to filter or add a group and press Enter — empty means any signed-in user"
        />
      )}
      {secretsSource && (
        <CloneSecretsSwitch
          slug={secretsSource.slug}
          toStatic={form.isStatic}
          checked={form.clonesSecrets}
          onChange={form.setCopySecrets}
        />
      )}
    </Stack>
  );
}
