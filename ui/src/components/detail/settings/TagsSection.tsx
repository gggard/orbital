"use client";

import Chip from "@mui/material/Chip";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import TagPicker from "@/components/TagPicker";
import { type SectionProps } from "./sectionProps";
import SettingsSection from "./SettingsSection";

export default function TagsSection({ values: v, set, errors, readOnly }: Readonly<SectionProps>) {
  return (
    <SettingsSection id="tags" description="Labels to find and group apps by, on the Apps page.">
      {readOnly ? (
        <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: "wrap" }}>
          {v.tags.length ? (
            v.tags.map((t) => <Chip key={t} label={t} size="small" />)
          ) : (
            <Typography variant="body2" color="text.secondary">
              No tags
            </Typography>
          )}
        </Stack>
      ) : (
        <TagPicker
          value={v.tags}
          onChange={(tags) => set("tags", tags)}
          helperText={errors.tags ?? "type to search existing tags or add a new one and press Enter"}
        />
      )}
    </SettingsSection>
  );
}
