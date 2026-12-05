"use client";

import Box from "@mui/material/Box";
import ToggleButton from "@mui/material/ToggleButton";
import ToggleButtonGroup from "@mui/material/ToggleButtonGroup";
import { categoryText, CATEGORY_DOT } from "@/components/StateDot";
import { CATEGORIES, CATEGORY_LABEL, type Category } from "@/lib/appsOverview";

/**
 * The fleet's health as a segmented state filter: `All 7 · Failed 1 · In
 * progress 1 · Running 5 · Sleeping 0`. One click shows a category; All
 * shows every app. A zero is greyed, never drawn in its status colour
 * (theme.ts), and stays clickable so a selected category can't trap you.
 * The categories come from `CATEGORY_OF` (lib/appsOverview.ts), which maps
 * every state of the API's enum.
 */
export default function FleetHealthStrip({
  counts,
  value,
  onChange,
}: {
  readonly counts: Record<Category | "all", number>;
  readonly value: Category | null;
  readonly onChange: (category: Category | null) => void;
}) {
  const segments: { key: Category | "all"; label: string }[] = [
    { key: "all", label: "All" },
    ...CATEGORIES.map((c) => ({ key: c, label: CATEGORY_LABEL[c] })),
  ];
  return (
    <ToggleButtonGroup
      exclusive
      size="small"
      aria-label="Filter by state"
      value={value ?? "all"}
      onChange={(_, v: Category | "all" | null) => {
        if (v !== null) onChange(v === "all" ? null : v);
      }}
      sx={{
        bgcolor: "action.hover",
        borderRadius: 1.25,
        p: 0.375,
        gap: 0.25,
        maxWidth: "100%",
        flexWrap: "wrap",
        flexShrink: 0,
        "& .MuiToggleButtonGroup-grouped": {
          border: 0,
          borderRadius: "8px !important",
          m: 0,
        },
      }}
    >
      {segments.map(({ key, label }) => {
        const n = counts[key];
        const zero = n === 0;
        return (
          <ToggleButton
            key={key}
            value={key}
            aria-label={`${label} ${n}`}
            sx={{
              px: 1,
              py: 0.5,
              gap: 0.75,
              whiteSpace: "nowrap",
              textTransform: "none",
              fontWeight: 500,
              color: zero ? "text.secondary" : "text.primary",
              "&.Mui-selected, &.Mui-selected:hover": {
                bgcolor: "background.paper",
                color: zero ? "text.secondary" : "text.primary",
                boxShadow: 1,
              },
            }}
          >
            {key !== "all" && (
              <Box
                aria-hidden
                sx={{
                  width: 7,
                  height: 7,
                  borderRadius: "50%",
                  bgcolor: zero ? "text.disabled" : CATEGORY_DOT[key],
                }}
              />
            )}
            {label}
            <Box
              component="span"
              sx={[
                { fontWeight: 650, fontVariantNumeric: "tabular-nums" },
                !zero && key !== "all" && categoryText(key),
              ]}
            >
              {n}
            </Box>
          </ToggleButton>
        );
      })}
    </ToggleButtonGroup>
  );
}
