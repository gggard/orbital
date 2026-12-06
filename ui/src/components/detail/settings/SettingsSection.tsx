"use client";

import Box from "@mui/material/Box";
import Typography from "@mui/material/Typography";
import type { ReactNode } from "react";
import { type SectionId, sectionTitle } from "./form";
import { sectionAnchor } from "./SectionNav";

/** A section of the Settings tab: its title and what it's about at the left,
 *  its fields at the right; stacked on narrow screens. A region named by its
 *  title, with an anchor id for the section nav. */
export default function SettingsSection({
  id,
  description,
  children,
}: Readonly<{ id: SectionId; description?: ReactNode; children: ReactNode }>) {
  const headingId = `${sectionAnchor(id)}-title`;
  return (
    <Box
      component="section"
      id={sectionAnchor(id)}
      aria-labelledby={headingId}
      sx={{
        display: "grid",
        gridTemplateColumns: { xs: "1fr", md: "minmax(180px, 2fr) 5fr" },
        columnGap: 4,
        rowGap: 1.5,
        py: 3,
        // under the sticky top bar (and the section row on phones)
        scrollMarginTop: { xs: 104, md: 64 },
        "& + &": { borderTop: 1, borderColor: "divider" },
      }}
    >
      <Box>
        <Typography
          id={headingId}
          component="h2"
          variant="subtitle1"
          tabIndex={-1}
          sx={{ fontWeight: 650, color: id === "danger" ? "error.main" : undefined, outline: "none" }}
        >
          {sectionTitle(id)}
        </Typography>
        {description && (
          <Typography variant="body2" color="text.secondary" component="div" sx={{ mt: 0.5 }}>
            {description}
          </Typography>
        )}
      </Box>
      <Box sx={{ minWidth: 0 }}>{children}</Box>
    </Box>
  );
}

/** A labelled block within a section (an anchor, e.g. #settings-hibernation). */
export function SubBlock({
  id,
  title,
  children,
}: Readonly<{ id: string; title?: string; children: ReactNode }>) {
  return (
    <Box id={`settings-${id}`} sx={{ scrollMarginTop: 72 }}>
      {title && (
        <Typography component="h3" variant="subtitle2" sx={{ mb: 1 }}>
          {title}
        </Typography>
      )}
      {children}
    </Box>
  );
}
