"use client";

import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Paper from "@mui/material/Paper";
import Slide from "@mui/material/Slide";
import Typography from "@mui/material/Typography";
import { type Effect, type FieldKey, FIELDS, type SectionId, sectionTitle } from "./form";

/** "Source › Main file, Branch · Tags › Tags": the changed fields by section. */
export function changeSummary(changed: readonly FieldKey[]): string {
  const bySection = new Map<SectionId, string[]>();
  for (const k of changed) {
    const { section, label } = FIELDS[k];
    bySection.set(section, [...(bySection.get(section) ?? []), label]);
  }
  return [...bySection].map(([s, labels]) => `${sectionTitle(s)} › ${labels.join(", ")}`).join(" · ");
}

const EFFECT_WORDS: Record<Effect, string> = {
  rebuild: "saving rebuilds the app",
  restart: "saving restarts the app",
  live: "applies at once",
};

/** The floating bar of the Settings tab while it has unsaved changes: what
 *  changed, what saving does, Discard and Save. */
export default function UnsavedChangesBar({
  changed,
  effect,
  blocked,
  error,
  busy,
  onSave,
  onDiscard,
}: Readonly<{
  changed: readonly FieldKey[];
  effect: Effect;
  // why it can't be saved yet (fields to fix), or ""
  blocked: string;
  // the API's refusal that no field could show, or ""
  error: string;
  busy: boolean;
  onSave: () => void;
  onDiscard: () => void;
}>) {
  const n = changed.length;
  return (
    <Box
      sx={{
        position: "fixed",
        zIndex: (t) => t.zIndex.snackbar - 1,
        bottom: { xs: 0, sm: 24 },
        left: 0,
        right: 0,
        display: "flex",
        justifyContent: "center",
        px: { xs: 0, sm: 3 },
        // the page stays clickable around the bar
        pointerEvents: "none",
      }}
    >
      <Slide direction="up" in={n > 0} mountOnEnter unmountOnExit>
        <Paper
          role="region"
          aria-label="Unsaved changes"
          elevation={8}
          sx={{
            pointerEvents: "auto",
            width: { xs: "100%", sm: "auto" },
            maxWidth: { md: 900 },
            borderRadius: { xs: 0, sm: 2 },
            // inverted: the text colour as background, in both colour schemes
            bgcolor: "text.primary",
            color: "background.paper",
            px: 2,
            py: 1.25,
            display: "flex",
            flexWrap: { xs: "wrap", sm: "nowrap" },
            alignItems: "center",
            gap: 1.5,
          }}
        >
          <Box sx={{ flexGrow: 1, minWidth: 0 }} aria-live="polite">
            <Typography variant="body2">
              <b>
                {n} unsaved change{n === 1 ? "" : "s"}
              </b>{" "}
              · {changeSummary(changed)} — {EFFECT_WORDS[effect]}
            </Typography>
            {blocked && (
              <Typography variant="caption" component="div" sx={{ opacity: 0.85 }}>
                {blocked}
              </Typography>
            )}
            {error && (
              <Typography
                variant="caption"
                component="div"
                role="alert"
                sx={{ fontWeight: 600, whiteSpace: "pre-wrap", wordBreak: "break-word" }}
              >
                Not saved: {error}
              </Typography>
            )}
          </Box>
          <Box sx={{ display: "flex", gap: 1, flexShrink: 0, ml: { xs: "auto", sm: 0 } }}>
            <Button
              variant="outlined"
              color="inherit"
              disabled={busy}
              onClick={onDiscard}
              sx={{ borderColor: "currentColor", "&.Mui-disabled": { color: "inherit", opacity: 0.5 } }}
            >
              Discard
            </Button>
            <Button
              variant="contained"
              loading={busy}
              disabled={!!blocked}
              onClick={onSave}
              sx={{ "&.Mui-disabled": { opacity: 0.6, bgcolor: "primary.main", color: "primary.contrastText" } }}
            >
              {effect === "rebuild" ? "Save and rebuild" : "Save"}
            </Button>
          </Box>
        </Paper>
      </Slide>
    </Box>
  );
}
