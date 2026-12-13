"use client";

import FormControlLabel from "@mui/material/FormControlLabel";
import Stack from "@mui/material/Stack";
import Switch from "@mui/material/Switch";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { DATA_DIR } from "@/lib/storage";
import { applies, fieldChanged, fmt, intervalHelperText, limits } from "./form";
import { type SectionProps, readOnlyInput } from "./sectionProps";
import SettingsSection, { SubBlock } from "./SettingsSection";

function Hibernation({ me, values: v, set, errors, readOnly }: Readonly<SectionProps>) {
  const l = limits(me);
  return (
    <SubBlock id="hibernation" title="Hibernation">
      <Stack spacing={1.5}>
        <FormControlLabel
          control={
            <Switch
              checked={v.hibernateEnabled}
              disabled={readOnly}
              onChange={(e) => set("hibernateEnabled", e.target.checked)}
            />
          }
          label={
            <Typography variant="body2">
              Sleep when idle (scales to zero, wakes automatically on the next visit)
            </Typography>
          }
        />
        {v.hibernateEnabled && (
          <TextField
            label="Idle timeout (hours)"
            type="number"
            size="small"
            sx={{ maxWidth: 260 }}
            placeholder={l.hibernateDefaultHours === null ? "platform default" : fmt(l.hibernateDefaultHours)}
            value={v.hibernateHours}
            onChange={(e) => set("hibernateHours", e.target.value)}
            error={!!errors.hibernateHours}
            slotProps={{
              htmlInput: { max: l.hibernateMaxHours ?? undefined },
              input: readOnlyInput(readOnly),
            }}
            helperText={intervalHelperText(errors.hibernateHours, [
              l.hibernateDefaultHours !== null && `platform default: ${fmt(l.hibernateDefaultHours)}h`,
              l.hibernateMaxHours !== null && `maximum: ${fmt(l.hibernateMaxHours)}h`,
            ])}
          />
        )}
      </Stack>
    </SubBlock>
  );
}

// Persistent storage (issue #360): added or grown, never shrunk; either
// restarts the app on its volume (a sleeping app gets it when it wakes).
function PersistentStorage(props: Readonly<SectionProps>) {
  const { app, me, values: v, set, errors, readOnly } = props;
  const offered = !!me?.storage_enabled;
  let hint = app.storage_size ? "can grow, never shrink" : "it can grow later, never shrink";
  if (me?.storage_max_size) hint += ` · maximum: ${me.storage_max_size}`;
  if (fieldChanged(app, "storageSize", v) && !errors.storageSize)
    hint = "saving restarts the app, with a few seconds of downtime";
  return (
    <SubBlock id="persistent-storage" title="Persistent storage">
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5 }}>
        {app.storage_size ? (
          <>
            A <b>{app.storage_size}</b> volume of the app&apos;s own, at <b>{DATA_DIR}</b>{" "}
            (<code>$ORBITAL_DATA_DIR</code>). Its files survive restarts, redeploys and hibernation;
            deleting the app deletes them.
          </>
        ) : (
          <>
            A volume of the app&apos;s own at <b>{DATA_DIR}</b> (<code>$ORBITAL_DATA_DIR</code>), for
            files that must survive restarts, redeploys and hibernation. The rest of the
            container&apos;s filesystem starts empty every time.
          </>
        )}
      </Typography>
      {offered && !readOnly ? (
        <TextField
          label={app.storage_size ? "Size" : "Size (e.g. 1Gi)"}
          size="small"
          sx={{ maxWidth: 360 }}
          placeholder="none"
          value={v.storageSize}
          onChange={(e) => set("storageSize", e.target.value)}
          error={!!errors.storageSize}
          helperText={errors.storageSize ?? hint}
        />
      ) : (
        !offered && (
          <Typography variant="body2" color="text.secondary">
            This platform doesn&apos;t offer persistent storage
            {app.storage_size ? " to new apps, so the volume can't grow." : "."}
          </Typography>
        )
      )}
    </SubBlock>
  );
}

export default function RuntimeSection(props: Readonly<SectionProps>) {
  const { app, me } = props;
  const storage = applies(app, "storageSize") && (me?.storage_enabled || app.storage_size);
  return (
    <SettingsSection
      id="runtime"
      description={
        storage ? (
          <>
            Hibernation, and a persistent volume at <code>{DATA_DIR}</code>.
          </>
        ) : (
          "When the app sleeps."
        )
      }
    >
      <Stack spacing={3}>
        <Hibernation {...props} />
        {storage && <PersistentStorage {...props} />}
      </Stack>
    </SettingsSection>
  );
}
