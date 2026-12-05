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
  }
  interface PaletteOptions {
    chart?: ChartPalette;
    link?: LinkPalette;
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
      },
    },
    dark: {
      palette: {
        primary: { main: "#ff6b5e" },
        link: { main: "#93b8df" },
        background: { default: "#0f1214", paper: "#16191c" },
        chart: { cpu: "#3987e5", mem: "#9085e9", views: "#1baf7a", viewers: "#eb6834" },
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
