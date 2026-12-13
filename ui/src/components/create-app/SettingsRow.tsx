"use client";

import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import Accordion from "@mui/material/Accordion";
import AccordionDetails from "@mui/material/AccordionDetails";
import AccordionSummary from "@mui/material/AccordionSummary";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import type { ReactNode } from "react";

/**
 * A secondary setting of the New app dialog, collapsed to one summary row
 * that shows its current value ("main · no tags · no volume"); the row
 * expands to edit it (issue #406). `tone` colours the value: a problem to
 * fix, or something worth a look.
 */
export default function SettingsRow({
  title,
  value,
  tone,
  expanded,
  onToggle,
  children,
}: Readonly<{
  title: string;
  value: ReactNode;
  tone?: "error" | "attention";
  expanded: boolean;
  onToggle: (expanded: boolean) => void;
  children: ReactNode;
}>) {
  let valueColor = "text.secondary";
  if (tone === "error") valueColor = "error.main";
  else if (tone === "attention") valueColor = "text.primary";
  return (
    <Accordion
      disableGutters
      elevation={0}
      square
      expanded={expanded}
      onChange={(_, open) => onToggle(open)}
      sx={{
        bgcolor: "transparent",
        borderBottom: 1,
        borderColor: "divider",
        "&::before": { display: "none" },
      }}
    >
      <AccordionSummary expandIcon={<ExpandMoreIcon />} sx={{ px: 0 }}>
        <Stack
          direction={{ xs: "column", sm: "row" }}
          spacing={{ xs: 0, sm: 1.5 }}
          sx={{ alignItems: { sm: "baseline" }, minWidth: 0 }}
        >
          <Typography variant="subtitle1" sx={{ fontWeight: 600, whiteSpace: "nowrap" }}>
            {title}
          </Typography>
          <Typography
            variant="body2"
            sx={{
              color: valueColor,
              fontWeight: tone ? 600 : 400,
              minWidth: 0,
              overflowWrap: "anywhere",
            }}
          >
            {value}
          </Typography>
        </Stack>
      </AccordionSummary>
      <AccordionDetails sx={{ px: 0, pb: 2 }}>{children}</AccordionDetails>
    </Accordion>
  );
}
