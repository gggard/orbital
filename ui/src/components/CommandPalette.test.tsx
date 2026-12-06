import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { makeApp, makeMe } from "@/test-utils/fixtures";
import { RECENT_KEY } from "@/lib/palette";
import { APPS_SEARCH_EVENT } from "@/lib/shortcuts";
import type { AppOut, Me } from "@/lib/types";
import CommandPalette from "./CommandPalette";

const mockUseMe = vi.fn();
const mockUseApps = vi.fn();
vi.mock("@/lib/api", () => ({
  useMe: () => mockUseMe(),
  useApps: () => mockUseApps(),
}));

const mockPush = vi.fn();
let mockPathname = "/";
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockPush }),
  usePathname: () => mockPathname,
}));

const APPS: AppOut[] = [
  makeApp({ id: "a1", slug: "sales-dashboard", state: "running", tags: ["finance"], owner_groups: ["data-science"], url: "https://sales.example.com" }),
  makeApp({ id: "a2", slug: "forecast", state: "build_failed", tags: ["ml"], owner_groups: ["data-science"], app_type: "python" }),
  makeApp({ id: "a3", slug: "handbook", state: "sleeping", tags: ["docs"], owner_groups: ["platform"], app_type: "static" }),
];

function signIn(me: Me | undefined = makeMe({ role: "creator" }), apps: Partial<ReturnType<typeof mockUseApps>> = {}) {
  mockUseMe.mockReturnValue({ data: me });
  mockUseApps.mockReturnValue({ data: APPS, error: undefined, isLoading: false, ...apps });
}

const ctrlK = () => fireEvent.keyDown(document.body, { key: "k", ctrlKey: true });
const input = () => screen.getByRole("combobox", { name: "Jump to an app or page" });
const options = () => screen.getAllByRole("option");
const optionLabels = () => options().map((o) => o.getAttribute("data-key"));
const selected = () => options().find((o) => o.getAttribute("aria-selected") === "true");

describe("CommandPalette", () => {
  let openSpy: ReturnType<typeof vi.spyOn>;
  beforeEach(() => {
    localStorage.clear();
    mockPush.mockReset();
    mockPathname = "/";
    openSpy = vi.spyOn(window, "open").mockImplementation(() => null);
  });
  afterEach(() => {
    openSpy.mockRestore();
  });

  it("renders nothing and listens to nothing when signed out", () => {
    mockUseMe.mockReturnValue({ data: undefined });
    const { container } = render(<CommandPalette />);
    expect(container).toBeEmptyDOMElement();
    ctrlK();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: "?" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("shows the trigger with its shortcut (Ctrl K off a Mac)", () => {
    signIn();
    render(<CommandPalette />);
    const trigger = screen.getByRole("button", { name: "Jump to an app or page" });
    expect(trigger).toHaveAttribute("aria-keyshortcuts", "Control+K");
    expect(trigger).toHaveAttribute("aria-haspopup", "dialog");
    expect(trigger).toHaveTextContent("Ctrl K");
  });

  it("shows ⌘K on a Mac", () => {
    const spy = vi.spyOn(navigator, "platform", "get").mockReturnValue("MacIntel");
    signIn();
    render(<CommandPalette />);
    const trigger = screen.getByRole("button", { name: "Jump to an app or page" });
    expect(trigger).toHaveTextContent("⌘K");
    expect(trigger).toHaveAttribute("aria-keyshortcuts", "Meta+K");
    spy.mockRestore();
  });

  it("opens from the trigger with the input focused, and returns focus on Esc", async () => {
    signIn();
    render(<CommandPalette />);
    const trigger = screen.getByRole("button", { name: "Jump to an app or page" });
    trigger.focus();
    fireEvent.click(trigger);
    const dialog = screen.getByRole("dialog", { name: "Jump to an app or page" });
    expect(input()).toHaveFocus();
    fireEvent.keyDown(dialog, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(trigger).toHaveFocus();
  });

  it("toggles with Ctrl+K and ⌘K", async () => {
    signIn();
    render(<CommandPalette />);
    ctrlK();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    fireEvent.keyDown(input(), { key: "k", metaKey: true });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("has the ARIA combobox wiring", () => {
    signIn();
    render(<CommandPalette />);
    ctrlK();
    const listbox = screen.getByRole("listbox", { name: "Results" });
    expect(input()).toHaveAttribute("aria-controls", listbox.id);
    expect(input()).toHaveAttribute("aria-expanded", "true");
    expect(input()).toHaveAttribute("aria-autocomplete", "list");
    expect(input()).toHaveAttribute("aria-activedescendant", selected()!.id);
  });

  it("lists pages then apps with a state and a type when empty; Admin for admins only", () => {
    signIn(makeMe({ role: "viewer" }));
    const { unmount } = render(<CommandPalette />);
    ctrlK();
    expect(optionLabels()).toEqual([
      "page:/",
      "page:/credentials",
      "page:/tokens",
      "app:a2",
      "app:a3",
      "app:a1",
    ]);
    const forecast = options()[3];
    expect(forecast).toHaveTextContent("forecast");
    expect(forecast).toHaveTextContent("Python");
    expect(forecast).toHaveTextContent("build failed");
    expect(options()[4]).toHaveTextContent("Static");
    expect(options()[4]).toHaveTextContent("sleeping");
    unmount();

    signIn(makeMe({ role: "admin" }));
    render(<CommandPalette />);
    ctrlK();
    expect(optionLabels()).toContain("page:/admin");
  });

  it("filters fuzzily by slug, tag and owner and announces the count", () => {
    signIn();
    render(<CommandPalette />);
    ctrlK();
    fireEvent.change(input(), { target: { value: "sd" } });
    expect(optionLabels()[0]).toBe("app:a1");
    fireEvent.change(input(), { target: { value: "platform" } });
    expect(optionLabels()).toEqual(["app:a3"]);
    expect(screen.getByRole("status")).toHaveTextContent("1 result");
    fireEvent.change(input(), { target: { value: "data" } });
    expect(screen.getByRole("status")).toHaveTextContent("2 results");
    fireEvent.change(input(), { target: { value: "qqqq" } });
    expect(screen.queryAllByRole("option")).toHaveLength(0);
    expect(screen.getByRole("status")).toHaveTextContent("No results");
    expect(screen.getByText("Nothing matches “qqqq”.")).toBeInTheDocument();
  });

  it("moves with the arrows, wrapping, and resets to the top on typing", () => {
    signIn();
    render(<CommandPalette />);
    ctrlK();
    expect(selected()).toBe(options()[0]);
    fireEvent.keyDown(input(), { key: "ArrowDown" });
    expect(selected()).toBe(options()[1]);
    expect(input()).toHaveAttribute("aria-activedescendant", options()[1].id);
    fireEvent.keyDown(input(), { key: "ArrowUp" });
    fireEvent.keyDown(input(), { key: "ArrowUp" });
    expect(selected()).toBe(options()[options().length - 1]);
    fireEvent.keyDown(input(), { key: "Home", ctrlKey: true });
    expect(selected()).toBe(options()[0]);
    fireEvent.keyDown(input(), { key: "End", ctrlKey: true });
    expect(selected()).toBe(options()[options().length - 1]);
    fireEvent.change(input(), { target: { value: "a" } });
    expect(selected()).toBe(options()[0]);
  });

  it("opens the app's page on Enter and remembers it", async () => {
    signIn();
    render(<CommandPalette />);
    ctrlK();
    fireEvent.change(input(), { target: { value: "forecast" } });
    fireEvent.keyDown(input(), { key: "Enter" });
    expect(mockPush).toHaveBeenCalledWith("/apps/a2");
    expect(JSON.parse(localStorage.getItem(RECENT_KEY)!)).toEqual(["app:a2"]);
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("opens a page on Enter", () => {
    signIn();
    render(<CommandPalette />);
    ctrlK();
    fireEvent.change(input(), { target: { value: "tokens" } });
    fireEvent.keyDown(input(), { key: "Enter" });
    expect(mockPush).toHaveBeenCalledWith("/tokens");
  });

  it("opens the app's URL in a new tab on Ctrl/⌘+Enter", () => {
    signIn();
    render(<CommandPalette />);
    ctrlK();
    fireEvent.change(input(), { target: { value: "sales" } });
    fireEvent.keyDown(input(), { key: "Enter", ctrlKey: true });
    expect(openSpy).toHaveBeenCalledWith("https://sales.example.com", "_blank", "noopener,noreferrer");
    expect(mockPush).not.toHaveBeenCalled();
  });

  it("opens on click, and in a new tab on ⌘-click", () => {
    signIn();
    render(<CommandPalette />);
    ctrlK();
    fireEvent.click(screen.getByText("Credentials", { selector: "span" }).closest("[role=option]")!);
    expect(mockPush).toHaveBeenCalledWith("/credentials");
    ctrlK();
    const handbook = options().find((o) => o.getAttribute("data-key") === "app:a3")!;
    fireEvent.mouseMove(handbook);
    expect(handbook).toHaveAttribute("aria-selected", "true");
    fireEvent.click(handbook, { metaKey: true });
    expect(openSpy).toHaveBeenCalledWith(APPS[2].url, "_blank", "noopener,noreferrer");
  });

  it("does nothing on Enter without results", () => {
    signIn();
    render(<CommandPalette />);
    ctrlK();
    fireEvent.change(input(), { target: { value: "qqqq" } });
    fireEvent.keyDown(input(), { key: "Enter" });
    fireEvent.keyDown(input(), { key: "ArrowDown" });
    expect(mockPush).not.toHaveBeenCalled();
    expect(input()).not.toHaveAttribute("aria-activedescendant");
  });

  it("puts the recent picks first under a heading", () => {
    localStorage.setItem(RECENT_KEY, JSON.stringify(["app:a3", "app:deleted", "page:/credentials"]));
    signIn();
    render(<CommandPalette />);
    ctrlK();
    const recent = screen.getByRole("group", { name: "Recent" });
    expect(within(recent).getAllByRole("option").map((o) => o.getAttribute("data-key"))).toEqual([
      "app:a3",
      "page:/credentials",
    ]);
    expect(screen.getByRole("group", { name: "Pages and apps" })).toBeInTheDocument();
  });

  it("tolerates bad data in storage", () => {
    localStorage.setItem(RECENT_KEY, "{not json");
    signIn();
    render(<CommandPalette />);
    ctrlK();
    expect(screen.queryByRole("group", { name: "Recent" })).not.toBeInTheDocument();
    expect(options().length).toBeGreaterThan(0);
  });

  it("still offers the pages while the apps load or fail", () => {
    signIn(makeMe(), { data: undefined, isLoading: true });
    const { unmount } = render(<CommandPalette />);
    ctrlK();
    expect(screen.getByText("Loading apps…")).toBeInTheDocument();
    expect(optionLabels()).toEqual(["page:/", "page:/credentials", "page:/tokens"]);
    unmount();

    signIn(makeMe(), { data: undefined, error: new Error("boom") });
    render(<CommandPalette />);
    ctrlK();
    expect(screen.getByText(/Couldn.t load the apps: boom/)).toBeInTheDocument();
    expect(optionLabels()).toHaveLength(3);
  });

  it("shows at most 50 of many apps and says so", () => {
    const many = Array.from({ length: 400 }, (_, i) =>
      makeApp({ id: `m${i}`, slug: `app-${String(i).padStart(3, "0")}-${"x".repeat(60)}` }),
    );
    signIn(makeMe(), { data: many });
    render(<CommandPalette />);
    ctrlK();
    fireEvent.change(input(), { target: { value: "xxx" } });
    expect(options()).toHaveLength(50);
    expect(screen.getByRole("status")).toHaveTextContent("400 results, showing the first 50");
  });

  it("doesn't open over another dialog", () => {
    signIn();
    render(
      <>
        <div role="dialog" aria-modal="true">
          other
        </div>
        <CommandPalette />
      </>,
    );
    ctrlK();
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
  });

  describe("shortcuts", () => {
    it("? opens the shortcuts help", async () => {
      signIn();
      render(<CommandPalette />);
      fireEvent.keyDown(document.body, { key: "?", shiftKey: true });
      const help = screen.getByRole("dialog", { name: "Keyboard shortcuts" });
      expect(help).toHaveTextContent("Jump to an app or page");
      expect(help).toHaveTextContent("Go to credentials");
      expect(within(help).getAllByText("g")).toHaveLength(2);
      fireEvent.keyDown(help, { key: "Escape" });
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    });

    it("g a and g c navigate", () => {
      signIn();
      render(<CommandPalette />);
      fireEvent.keyDown(document.body, { key: "g" });
      fireEvent.keyDown(document.body, { key: "c" });
      expect(mockPush).toHaveBeenLastCalledWith("/credentials");
      fireEvent.keyDown(document.body, { key: "g" });
      fireEvent.keyDown(document.body, { key: "a" });
      expect(mockPush).toHaveBeenLastCalledWith("/");
    });

    it("don't fire while the help is open, and the help closes before navigating", async () => {
      signIn();
      render(<CommandPalette />);
      fireEvent.keyDown(document.body, { key: "?", shiftKey: true });
      const help = screen.getByRole("dialog", { name: "Keyboard shortcuts" });
      fireEvent.keyDown(help, { key: "g" });
      fireEvent.keyDown(help, { key: "a" });
      fireEvent.keyDown(help, { key: "k", ctrlKey: true });
      expect(mockPush).not.toHaveBeenCalled();
      expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
      fireEvent.keyDown(help, { key: "Escape" });
      // right away, while the help fades out
      fireEvent.keyDown(document.body, { key: "k", ctrlKey: true });
      expect(screen.getByRole("combobox")).toBeInTheDocument();
    });

    it("typing in the palette never triggers them", () => {
      signIn();
      render(<CommandPalette />);
      ctrlK();
      for (const key of ["g", "c", "/", "?"]) fireEvent.keyDown(input(), { key });
      expect(mockPush).not.toHaveBeenCalled();
      expect(screen.queryByRole("dialog", { name: "Keyboard shortcuts" })).not.toBeInTheDocument();
    });

    it("/ focuses the apps search on the apps page", () => {
      signIn();
      render(
        <>
          <input aria-label="search apps" data-shortcut="apps-search" />
          <CommandPalette />
        </>,
      );
      const notCancelled = fireEvent.keyDown(document.body, { key: "/" });
      expect(screen.getByLabelText("search apps")).toHaveFocus();
      expect(notCancelled).toBe(false); // no "/" typed into it
    });

    it("/ dispatches the apps-search event first", () => {
      signIn();
      const listener = vi.fn((e: Event) => e.preventDefault());
      window.addEventListener(APPS_SEARCH_EVENT, listener);
      render(<CommandPalette />);
      fireEvent.keyDown(document.body, { key: "/" });
      expect(listener).toHaveBeenCalled();
      expect(mockPush).not.toHaveBeenCalled();
      window.removeEventListener(APPS_SEARCH_EVENT, listener);
    });

    it("/ goes to the apps page from elsewhere and focuses its search there", async () => {
      mockPathname = "/credentials";
      signIn();
      render(<CommandPalette />);
      fireEvent.keyDown(document.body, { key: "/" });
      expect(mockPush).toHaveBeenCalledWith("/");
      const search = document.createElement("input");
      search.setAttribute("data-shortcut", "apps-search");
      await act(async () => {
        document.body.appendChild(search);
        await Promise.resolve();
      });
      expect(search).toHaveFocus();
      search.remove();
    });

    it("/ does nothing on the apps page without a search field", () => {
      signIn();
      render(<CommandPalette />);
      fireEvent.keyDown(document.body, { key: "/" });
      expect(mockPush).not.toHaveBeenCalled();
    });
  });
});
