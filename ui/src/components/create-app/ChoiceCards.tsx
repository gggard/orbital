"use client";

import Box from "@mui/material/Box";
import Radio from "@mui/material/Radio";
import RadioGroup from "@mui/material/RadioGroup";
import Typography from "@mui/material/Typography";
import { type ReactNode, useId } from "react";
import { linkColor } from "@/theme";

export interface Choice<T extends string> {
  value: T;
  title: string;
  description?: ReactNode;
  // a short mark under the description, e.g. "detected"
  badge?: string;
  disabled?: boolean;
}

/**
 * A radio group drawn as cards (the New app dialog's app type and
 * visibility, issue #406): the whole card is the radio's label, arrow keys
 * move between cards. The selection is drawn in the link colour, not the
 * primary red, which is for the one primary action (theme.ts).
 */
export default function ChoiceCards<T extends string>({
  label,
  value,
  choices,
  onChange,
  columns,
}: Readonly<{
  label: string;
  value: T;
  choices: Choice<T>[];
  onChange: (value: T) => void;
  columns: number;
}>) {
  const id = useId();
  return (
    <Box>
      <Typography id={`${id}-label`} variant="subtitle2" component="div" sx={{ mb: 1 }}>
        {label}
      </Typography>
      <RadioGroup
        aria-labelledby={`${id}-label`}
        name={id}
        value={value}
        onChange={(e) => onChange(e.target.value as T)}
        sx={{
          display: "grid",
          gap: 1.5,
          gridTemplateColumns: { xs: "1fr", sm: `repeat(${columns}, minmax(0, 1fr))` },
        }}
      >
        {choices.map((c) => {
          const selected = c.value === value;
          const descId = `${id}-${c.value}-desc`;
          return (
            <Box
              key={c.value}
              component="label"
              sx={{
                display: "flex",
                alignItems: "flex-start",
                gap: 0.5,
                p: 1.25,
                pr: 2,
                borderRadius: 2,
                border: "1px solid",
                borderColor: selected ? linkColor : "divider",
                boxShadow: selected ? `inset 0 0 0 1px ${linkColor}` : "none",
                bgcolor: selected ? "action.hover" : "transparent",
                cursor: c.disabled ? "default" : "pointer",
                opacity: c.disabled ? 0.6 : 1,
                "&:hover": c.disabled ? {} : { borderColor: selected ? linkColor : "text.secondary" },
                "&:has(input:focus-visible)": { outline: `2px solid ${linkColor}`, outlineOffset: 2 },
              }}
            >
              <Radio
                value={c.value}
                disabled={c.disabled}
                size="small"
                sx={{ p: 0.5, "&.Mui-checked": { color: linkColor } }}
                slotProps={{
                  input: {
                    "aria-label": c.badge ? `${c.title} (${c.badge})` : c.title,
                    ...(c.description ? { "aria-describedby": descId } : {}),
                  },
                }}
              />
              <Box sx={{ minWidth: 0, pt: 0.5 }}>
                <Typography variant="body1" sx={{ fontWeight: 600, lineHeight: 1.3 }}>
                  {c.title}
                </Typography>
                {c.description && (
                  <Typography id={descId} variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
                    {c.description}
                  </Typography>
                )}
                {c.badge && (
                  <Typography
                    variant="caption"
                    sx={{ display: "block", mt: 0.5, fontWeight: 600, color: linkColor }}
                  >
                    {c.badge}
                  </Typography>
                )}
              </Box>
            </Box>
          );
        })}
      </RadioGroup>
    </Box>
  );
}
