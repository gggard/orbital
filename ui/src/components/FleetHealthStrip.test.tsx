import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import FleetHealthStrip from "./FleetHealthStrip";

const COUNTS = { all: 7, failed: 1, in_progress: 1, running: 5, sleeping: 0 };

describe("FleetHealthStrip", () => {
  it("shows every category with its count, All first", () => {
    render(<FleetHealthStrip counts={COUNTS} value={null} onChange={vi.fn()} />);
    const buttons = screen.getAllByRole("button");
    expect(buttons.map((b) => b.getAttribute("aria-label"))).toEqual([
      "All 7",
      "Failed 1",
      "In progress 1",
      "Running 5",
      "Sleeping 0",
    ]);
    expect(screen.getByRole("group", { name: "Filter by state" })).toBeInTheDocument();
  });

  it("marks the selected category, All when there's none", () => {
    const { rerender } = render(<FleetHealthStrip counts={COUNTS} value={null} onChange={vi.fn()} />);
    expect(screen.getByRole("button", { name: "All 7" })).toHaveAttribute("aria-pressed", "true");
    rerender(<FleetHealthStrip counts={COUNTS} value="failed" onChange={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Failed 1" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "All 7" })).toHaveAttribute("aria-pressed", "false");
  });

  it("filters on click, and All clears the filter", () => {
    const onChange = vi.fn();
    const { rerender } = render(<FleetHealthStrip counts={COUNTS} value={null} onChange={onChange} />);
    fireEvent.click(screen.getByRole("button", { name: "In progress 1" }));
    expect(onChange).toHaveBeenLastCalledWith("in_progress");
    rerender(<FleetHealthStrip counts={COUNTS} value="in_progress" onChange={onChange} />);
    fireEvent.click(screen.getByRole("button", { name: "All 7" }));
    expect(onChange).toHaveBeenLastCalledWith(null);
  });

  it("keeps the selection when the selected segment is clicked again", () => {
    const onChange = vi.fn();
    render(<FleetHealthStrip counts={COUNTS} value="running" onChange={onChange} />);
    fireEvent.click(screen.getByRole("button", { name: "Running 5" }));
    expect(onChange).not.toHaveBeenCalled();
  });

  it("greys a zero count, never drawing it in its status colour, and keeps it clickable", () => {
    const onChange = vi.fn();
    render(
      <FleetHealthStrip
        counts={{ all: 2, failed: 0, in_progress: 0, running: 2, sleeping: 0 }}
        value={null}
        onChange={onChange}
      />,
    );
    const color = (el: HTMLElement) => getComputedStyle(el).color;
    const zeros = screen.getAllByText("0");
    expect(zeros).toHaveLength(3);
    const secondary = color(zeros[2]); // sleeping: never had a status colour
    expect(zeros.map(color)).toEqual([secondary, secondary, secondary]);
    expect(color(screen.getAllByText("2")[1])).not.toBe(secondary); // running keeps green
    fireEvent.click(screen.getByRole("button", { name: "Failed 0" }));
    expect(onChange).toHaveBeenCalledWith("failed");
  });
});
