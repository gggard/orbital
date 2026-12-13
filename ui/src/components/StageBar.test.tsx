import { describe, expect, it } from "vitest";
import { render, screen, within } from "@testing-library/react";
import StageBar from "./StageBar";

describe("StageBar", () => {
  it("lists the four stages in order, each with its status for screen readers", () => {
    render(
      <StageBar statuses={{ fetch: "done", detect: "done", build: "active", deploy: "pending" }} />,
    );
    const list = screen.getByRole("list", { name: "Build stages" });
    expect(within(list).getAllByRole("listitem").map((li) => li.getAttribute("aria-label"))).toEqual([
      "Fetch: done",
      "Detect: done",
      "Build: running",
      "Deploy: not started",
    ]);
  });

  it("says when a stage's status isn't known", () => {
    render(
      <StageBar
        statuses={{ fetch: "unknown", detect: "unknown", build: "unknown", deploy: "pending" }}
      />,
    );
    expect(screen.getByRole("listitem", { name: "Fetch: status unknown" })).toBeInTheDocument();
    expect(document.querySelectorAll('[data-status="unknown"]')).toHaveLength(3);
  });
});
