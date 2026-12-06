import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { guardedLeave, hasUnsavedSettings, leavingTarget, setLeaveGuard } from "./leaveGuard";
import { changeSummary } from "./UnsavedChangesBar";

afterEach(() => setLeaveGuard(null));

describe("guardedLeave", () => {
  it("goes on at once without a guard", () => {
    const proceed = vi.fn();
    expect(hasUnsavedSettings()).toBe(false);
    guardedLeave(proceed);
    expect(proceed).toHaveBeenCalled();
  });

  it("hands the way on to the guard while there are unsaved changes", () => {
    const guard = vi.fn();
    const proceed = vi.fn();
    setLeaveGuard(guard);
    expect(hasUnsavedSettings()).toBe(true);
    guardedLeave(proceed);
    expect(proceed).not.toHaveBeenCalled();
    expect(guard).toHaveBeenCalledWith(proceed);
  });
});

describe("leavingTarget", () => {
  it("is another tab or a link to another console page", () => {
    render(
      <>
        <button role="tab" aria-selected="false">
          <span>Logs</span>
        </button>
        <button role="tab" aria-selected="true">
          Settings
        </button>
        <a href="/credentials">
          <b>in-app</b>
        </a>
        <a href="#settings-tags">anchor</a>
        <a href="https://example.com/docs">elsewhere</a>
        <a href="/x" target="_blank">
          new tab
        </a>
        <a href="/file" download>
          download
        </a>
        <button>plain</button>
      </>,
    );
    expect(leavingTarget(screen.getByText("Logs"))).toBe(screen.getByRole("tab", { name: "Logs" }));
    expect(leavingTarget(screen.getByText("in-app"))).toBe(screen.getByRole("link", { name: "in-app" }));
    for (const text of ["Settings", "anchor", "elsewhere", "new tab", "download", "plain"])
      expect(leavingTarget(screen.getByText(text))).toBeNull();
    expect(leavingTarget(null)).toBeNull();
  });
});

describe("changeSummary", () => {
  it("groups the changed fields by section, in order", () => {
    expect(changeSummary(["mainFile"])).toBe("Source › Main file");
    expect(changeSummary(["branch", "mainFile", "pollEnabled", "storageSize", "tags"])).toBe(
      "Source › Branch, Main file · Automatic deploys › Deploy on · Runtime & storage › Persistent storage · Tags › Tags",
    );
  });
});
