import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { ThemeProvider } from "@mui/material/styles";
import theme from "@/theme";
import UnsavedChangesBar, { BAR_BACKGROUND } from "./UnsavedChangesBar";

describe("UnsavedChangesBar", () => {
  it("is opaque: the page doesn't show through it", () => {
    render(
      <ThemeProvider theme={theme}>
        <UnsavedChangesBar
          changed={["repoUrl"]}
          effect="rebuild"
          blocked=""
          error=""
          busy={false}
          onSave={() => {}}
          onDiscard={() => {}}
        />
      </ThemeProvider>,
    );
    const bar = screen.getByRole("region", { name: "Unsaved changes" });
    expect(bar).toHaveTextContent("1 unsaved change · Source › Repository — saving rebuilds the app");
    // the light scheme's text colour, rgba(0, 0, 0, 0.87), let the page through
    expect(getComputedStyle(bar).backgroundColor).toBe("rgb(33, 33, 33)");
    for (const color of Object.values(BAR_BACKGROUND)) expect(color).toMatch(/^#[0-9a-f]{6}$/);
  });
});
