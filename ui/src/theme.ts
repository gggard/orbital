"use client";

import { createTheme } from "@mui/material/styles";

export const mono =
  "var(--font-geist-mono),'SF Mono',ui-monospace,Menlo,Consolas,monospace";

// CSS custom properties (not theme.palette.chart.* via useTheme()) so chart
// colors resolve correctly - light/dark included - without every component
// that draws a sparkline needing to render inside this app's ThemeProvider
// (e.g. in isolated component tests).
export const chartColors = {
  cpu: "var(--mui-palette-chart-cpu)",
  mem: "var(--mui-palette-chart-mem)",
  views: "var(--mui-palette-chart-views)",
  viewers: "var(--mui-palette-chart-viewers)",
};

/**
 * The colour of links (MUI `Link`, the app URL, any `href` drawn as text),
 * for `sx`: `color: linkColor`. A CSS variable, like `chartColors`, so it
 * follows the colour scheme. `Link` uses it by default.
 */
export const linkColor = "var(--mui-palette-link-main)";

/**
 * The build log surface (BuildLog, issue #404): dark in both colour schemes,
 * as CSS variables like `chartColors`. Text pairs meet WCAG AA on their
 * backgrounds in both schemes: fg 13.5:1 on bg; muted 6.3:1 on bg and header,
 * 5.9:1 on errorBg; errorFg 9:1 on errorBg; ok and fail 6.7:1 on header.
 */
export const logColors = {
  bg: "var(--mui-palette-log-bg)",
  header: "var(--mui-palette-log-header)",
  border: "var(--mui-palette-log-border)",
  fg: "var(--mui-palette-log-fg)",
  muted: "var(--mui-palette-log-muted)",
  errorBg: "var(--mui-palette-log-errorBg)",
  errorFg: "var(--mui-palette-log-errorFg)",
  ok: "var(--mui-palette-log-ok)",
  fail: "var(--mui-palette-log-fail)",
};

interface LogPalette {
  bg: string;
  header: string;
  border: string;
  fg: string;
  muted: string;
  errorBg: string;
  errorFg: string;
  ok: string;
  fail: string;
}

interface ChartPalette {
  cpu: string;
  mem: string;
  views: string;
  viewers: string;
}

interface LinkPalette {
  main: string;
}

declare module "@mui/material/styles" {
  interface Palette {
    chart: ChartPalette;
    link: LinkPalette;
    log: LogPalette;
  }
  interface PaletteOptions {
    chart?: ChartPalette;
    link?: LinkPalette;
    log?: LogPalette;
  }
}

// Colour rule: red (primary) is for the one primary action of a screen
// (contained button), errors and destructive actions (color="error"), never
// for navigation. Links take the neutral `link` blue-slate (AA on both
// backgrounds: 6.7:1 on #fafafa, 8.5:1 on #16191c); text and outlined
// buttons with the default colour are drawn in the text colour. Zero counts
// are drawn in text.secondary, never in a status colour.
const theme = createTheme({
  cssVariables: { colorSchemeSelector: "class" },
  colorSchemes: {
    light: {
      palette: {
        primary: { main: "#d93b2b" },
        link: { main: "#2b5c8a" },
        background: { default: "#fafafa" },
        chart: { cpu: "#2a78d6", mem: "#4a3aa7", views: "#1baf7a", viewers: "#eb6834" },
        log: {
          bg: "#1b1f23", header: "#23282d", border: "#30363d", fg: "#e6e8eb",
          muted: "#a2abb5", errorBg: "#4a1f1f", errorFg: "#ffc1ba", ok: "#6fdc8c", fail: "#ff8f85",
        },
      },
    },
    dark: {
      palette: {
        primary: { main: "#ff6b5e" },
        link: { main: "#93b8df" },
        background: { default: "#0f1214", paper: "#16191c" },
        chart: { cpu: "#3987e5", mem: "#9085e9", views: "#1baf7a", viewers: "#eb6834" },
        log: {
          bg: "#0b0d0f", header: "#14181b", border: "#262b31", fg: "#e6e8eb",
          muted: "#9ba4ae", errorBg: "#43191a", errorFg: "#ffc1ba", ok: "#6fdc8c", fail: "#ff8f85",
        },
      },
    },
  },
  shape: { borderRadius: 10 },
  typography: {
    fontFamily:
      "var(--font-geist-sans),Roboto,'Helvetica Neue',Arial,sans-serif",
    h5: { fontWeight: 650 },
    h6: { fontWeight: 600 },
    button: { textTransform: "none", fontWeight: 600 },
  },
  components: {
    MuiCard: {
      defaultProps: { variant: "outlined" },
    },
    MuiAppBar: {
      styleOverrides: { root: { backgroundImage: "none" } },
    },
    MuiLink: {
      defaultProps: { color: "link.main" },
      styleOverrides: {
        root: {
          variants: [
            {
              // MUI sets the underline colour inline from the light palette
              // for a custom colour; this one follows the colour scheme
              props: { color: "link.main" },
              style: {
                textDecorationColor: "rgba(var(--mui-palette-link-mainChannel) / 0.4)",
              },
            },
          ],
        },
      },
    },
    MuiButton: {
      styleOverrides: {
        root: {
          variants: [
            {
              // secondary actions (text and outlined buttons) in the text
              // colour; contained buttons keep the primary red
              props: { color: "primary", variant: "text" },
              style: {
                "--variant-textColor": "var(--mui-palette-text-primary)",
                "&:hover": { "--variant-textBg": "var(--mui-palette-action-hover)" },
              },
            },
            {
              props: { color: "primary", variant: "outlined" },
              style: {
                "--variant-outlinedColor": "var(--mui-palette-text-primary)",
                "--variant-outlinedBorder": "var(--mui-palette-divider)",
                "&:hover": {
                  "--variant-outlinedBg": "var(--mui-palette-action-hover)",
                  "--variant-outlinedBorder": "var(--mui-palette-text-secondary)",
                },
              },
            },
          ],
        },
      },
    },
  },
});

export default theme;
