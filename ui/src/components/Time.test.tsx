import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import Time from "./Time";

// local times, so days and dates follow the test machine's calendar
const NOW = new Date(2026, 11, 5, 12, 0, 0);
const ago = (sec: number) => new Date(NOW.getTime() - sec * 1000).toISOString();

function timeEl(container: HTMLElement): HTMLTimeElement {
  const el = container.querySelector("time");
  if (!el) throw new Error("no <time> element");
  return el;
}

describe("Time", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval", "setTimeout", "clearTimeout"] });
    vi.setSystemTime(NOW);
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it.each([
    [30, "just now"],
    [5 * 60, "5 min ago"],
    [2 * 3600, "2 h ago"],
    [24 * 3600, "yesterday"],
    [3 * 24 * 3600, "3 days ago"],
  ])("renders %i seconds ago as %s", (sec, text) => {
    render(<Time value={ago(sec)} />);
    expect(screen.getByText(text)).toBeInTheDocument();
  });

  it("renders a date after a week, with the year when it differs", () => {
    const { rerender } = render(<Time value={new Date(2026, 10, 20, 9, 0)} />);
    expect(screen.getByText("Nov 20")).toBeInTheDocument();
    rerender(<Time value={new Date(2025, 5, 7, 9, 0)} />);
    expect(screen.getByText("Jun 7, 2025")).toBeInTheDocument();
  });

  it("puts the ISO time in dateTime and the UTC time in the title", () => {
    const { container } = render(<Time value="2026-12-05T10:00:00.000Z" />);
    const el = timeEl(container);
    expect(el.tagName).toBe("TIME");
    expect(el).toHaveAttribute("datetime", "2026-12-05T10:00:00.000Z");
    expect(el).toHaveAttribute("title", "2026-12-05 10:00:00 UTC");
  });

  it("normalises dateTime to UTC ISO 8601 whatever the input offset", () => {
    const { container } = render(<Time value="2026-12-05T11:00:00+01:00" />);
    expect(timeEl(container)).toHaveAttribute("datetime", "2026-12-05T10:00:00.000Z");
  });

  it("shows the UTC time in a tooltip that describes the element on hover", async () => {
    const { container } = render(<Time value={ago(2 * 3600)} />);
    const el = timeEl(container);
    fireEvent.mouseOver(el);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    const tooltip = screen.getByRole("tooltip");
    expect(tooltip).toHaveTextContent(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} UTC$/);
    expect(el).toHaveAttribute("aria-describedby", tooltip.id);
    // the visible text stays the element's name
    expect(el).toHaveTextContent("2 h ago");
  });

  it("swaps text and tooltip with variant='absolute'", () => {
    const { container } = render(<Time value="2026-12-05T10:00:00Z" variant="absolute" />);
    const el = timeEl(container);
    expect(el).toHaveTextContent("2026-12-05 10:00:00 UTC");
    expect(el).toHaveAttribute("title", expect.stringMatching(/ago$|^just now$/));
  });

  it("refreshes the relative text once a minute", () => {
    render(<Time value={ago(30)} />);
    expect(screen.getByText("just now")).toBeInTheDocument();
    act(() => {
      vi.advanceTimersByTime(60_000);
    });
    expect(screen.getByText("1 min ago")).toBeInTheDocument();
    act(() => {
      vi.advanceTimersByTime(59 * 60_000);
    });
    expect(screen.getByText("1 h ago")).toBeInTheDocument();
  });

  it("shares one timer between instances and stops it when the last unmounts", () => {
    const { unmount } = render(
      <>
        <Time value={ago(30)} />
        <Time value={ago(90)} />
      </>,
    );
    expect(vi.getTimerCount()).toBe(1);
    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });

  it.each([null, undefined, "", "not a date"])("shows the fallback for %j", (value) => {
    const { container } = render(<Time value={value} />);
    expect(container.querySelector("time")).toBeNull();
    expect(container).toHaveTextContent("—");
  });

  it("takes a custom fallback", () => {
    render(<Time value={null} fallback="never" />);
    expect(screen.getByText("never")).toBeInTheDocument();
  });
});
