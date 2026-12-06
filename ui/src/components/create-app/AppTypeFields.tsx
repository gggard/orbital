"use client";

import Box from "@mui/material/Box";
import MenuItem from "@mui/material/MenuItem";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import type { ReactNode } from "react";
import ChoiceCards from "@/components/create-app/ChoiceCards";
import type { CreateAppForm } from "@/components/create-app/useCreateAppForm";
import { PYTHON_TEMPLATES, templateFor } from "@/lib/pythonApps";
import type { AppType } from "@/lib/types";
import { mono } from "@/theme";

type FormProps = Readonly<{ form: CreateAppForm }>;

const TYPE_CHOICES: { value: AppType; title: string; description: ReactNode }[] = [
  {
    value: "streamlit",
    title: "Streamlit",
    description: (
      <>
        a script run by <span style={{ fontFamily: mono }}>streamlit run</span>
      </>
    ),
  },
  { value: "python", title: "Python web app", description: "Gradio, Dash, FastAPI… with a start command" },
  { value: "static", title: "Static site", description: "built HTML, optional build command" },
];

const row = { direction: { xs: "column", sm: "row" }, spacing: 2 } as const;

// The app type, the detected one badged.
export function TypeCards({ form }: FormProps) {
  return (
    <ChoiceCards
      label="App type"
      value={form.effectiveType}
      columns={3}
      choices={TYPE_CHOICES.map((c) => ({
        ...c,
        badge: c.value === form.detected ? "detected" : undefined,
      }))}
      onChange={(v) => {
        form.setAppType(v);
        form.setTypeChosen(true);
      }}
    />
  );
}

function NameField({ form }: FormProps) {
  const slugInvalid = form.effectiveSlug !== "" && !form.slugOk;
  return (
    <TextField
      label="Name"
      required
      size="small"
      fullWidth
      value={form.effectiveSlug}
      onChange={(e) => {
        form.setSlug(e.target.value.toLowerCase());
        form.setSlugEdited(true);
      }}
      error={slugInvalid}
      helperText={slugInvalid ? "lowercase letters, digits and dashes only" : undefined}
      // the URL preview describes it, unless the error does
      slotProps={{
        htmlInput: slugInvalid ? {} : { "aria-describedby": "new-app-url-preview" },
      }}
    />
  );
}

function PythonSelect({ form }: FormProps) {
  return (
    <TextField
      label="Python"
      size="small"
      select
      sx={{ minWidth: 100, flexShrink: 0 }}
      value={form.python}
      onChange={(e) => form.setPython(e.target.value)}
    >
      {form.pythonVersions.map((v) => (
        <MenuItem key={v} value={v}>
          {v}
        </MenuItem>
      ))}
    </TextField>
  );
}

function StreamlitFields({ form }: FormProps) {
  return (
    <Stack {...row}>
      <NameField form={form} />
      <TextField
        label="Main file"
        size="small"
        fullWidth
        value={form.effectiveMainFile}
        onChange={(e) => {
          form.setMainFile(e.target.value);
          form.setMainFileEdited(true);
        }}
        slotProps={{ htmlInput: { style: { fontFamily: mono } } }}
      />
      <PythonSelect form={form} />
    </Stack>
  );
}

function PythonFields({ form }: FormProps) {
  const { commandError, healthError } = form;
  const template = templateFor(form.startCommand);
  const chooseTemplate = (id: string) => {
    const chosen = PYTHON_TEMPLATES.find((t) => t.id === id) ?? PYTHON_TEMPLATES[0];
    // "custom" keeps what was typed, as a starting point
    if (chosen.command) form.setStartCommand(chosen.command);
    form.setHealthPath(chosen.healthPath);
  };
  return (
    <>
      <Stack {...row}>
        <NameField form={form} />
        <TextField
          label="Framework"
          size="small"
          select
          fullWidth
          value={template.id}
          onChange={(e) => chooseTemplate(e.target.value)}
        >
          {PYTHON_TEMPLATES.map((t) => (
            <MenuItem key={t.id} value={t.id}>
              {t.label}
            </MenuItem>
          ))}
        </TextField>
        <PythonSelect form={form} />
      </Stack>
      <Stack {...row} sx={{ pt: 1.5 }}>
        <TextField
          label="Start command"
          required
          size="small"
          fullWidth
          value={form.startCommand}
          onChange={(e) => form.setStartCommand(e.target.value)}
          error={!!commandError}
          helperText={
            commandError || `${template.hint}; run from the repository root, without a shell`
          }
          slotProps={{ input: { sx: { fontFamily: mono, fontSize: "0.85rem" } } }}
          sx={{ flex: 2 }}
        />
        <TextField
          label="Health check path"
          size="small"
          value={form.healthPath}
          onChange={(e) => form.setHealthPath(e.target.value)}
          error={!!healthError}
          helperText={healthError || "must answer 200 once the app is ready"}
          sx={{ flex: 1 }}
        />
      </Stack>
    </>
  );
}

function StaticFields({ form }: FormProps) {
  return (
    <Stack {...row}>
      <NameField form={form} />
      <TextField
        label="Build command (optional)"
        size="small"
        fullWidth
        placeholder="npm run build"
        value={form.buildCommand}
        onChange={(e) => form.setBuildCommand(e.target.value)}
        helperText="leave empty to serve the repo's files as-is"
      />
      <TextField
        label="Output directory"
        size="small"
        fullWidth
        value={form.outputDir}
        onChange={(e) => form.setOutputDir(e.target.value)}
      />
    </Stack>
  );
}

function UrlPreview({ form }: FormProps) {
  const { effectiveSlug } = form;
  return (
    <Typography id="new-app-url-preview" variant="body2" color="text.secondary">
      Will be served at{" "}
      <Box component="span" sx={{ fontFamily: mono, fontWeight: 600, color: "text.primary" }}>
        {form.servedAt ?? `${effectiveSlug || "<name>"}.<apps domain>`}
      </Box>
      {!form.slugEdited && effectiveSlug && " · name filled in from the repository"}
    </Typography>
  );
}

// The name and the chosen type's fields, then where the app will be served.
export default function AppTypeFields({ form }: FormProps) {
  return (
    <Stack spacing={1}>
      {form.effectiveType === "streamlit" && <StreamlitFields form={form} />}
      {form.isPython && <PythonFields form={form} />}
      {form.isStatic && <StaticFields form={form} />}
      <UrlPreview form={form} />
    </Stack>
  );
}
