import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, renderHook } from "@testing-library/react";
import {
  APPS_SEARCH_EVENT,
  focusWhenPresent,
  isPaletteCombo,
  isTypingTarget,
  requestAppsSearch,
  SEQUENCE_TIMEOUT_MS,
  useIsMac,
  useShortcuts,
  type ShortcutHandlers,
} from "./shortcuts";

function handlers() {
  return {
    onPalette: vi.fn<ShortcutHandlers["onPalette"]>(),
    onSearch: vi.fn<ShortcutHandlers["onSearch"]>(),
    onGo: vi.fn<ShortcutHandlers["onGo"]>(),
    onHelp: vi.fn<ShortcutHandlers["onHelp"]>(),
  };
}

describe("isTypingTarget", () => {
  it.each([
    ["a text input", "<input type='text' />", true],
    ["a search input", "<input type='search' />", true],
    ["an input without type", "<input />", true],
    ["a textarea", "<textarea></textarea>", true],
    ["a select", "<select><option>a</option></select>", true],
    ["a contenteditable", "<div contenteditable='true'></div>", true],
    ["a combobox", "<div role='combobox' tabindex='0'></div>", true],
    ["a checkbox", "<input type='checkbox' />", false],
    ["a button", "<button>b</button>", false],
    ["a link", "<a href='/'>l</a>", false],
    ["a div", "<div></div>", false],
  ])("%s → %s", (_, html, expected) => {
    document.body.innerHTML = html;
    expect(isTypingTarget(document.body.firstElementChild)).toBe(expected);
  });

  it("is true inside a contenteditable", () => {
    document.body.innerHTML = "<div contenteditable='true'><span>x</span></div>";
    expect(isTypingTarget(document.querySelector("span"))).toBe(true);
    document.body.innerHTML = "<div contenteditable='false'><span>x</span></div>";
    expect(isTypingTarget(document.querySelector("span"))).toBe(false);
  });

  it("is false for non-elements", () => {
    expect(isTypingTarget(null)).toBe(false);
    expect(isTypingTarget(window)).toBe(false);
  });
});

describe("isPaletteCombo", () => {
  const ev = (init: KeyboardEventInit) => new KeyboardEvent("keydown", init);
  it("accepts ⌘K and Ctrl+K", () => {
    expect(isPaletteCombo(ev({ key: "k", metaKey: true }))).toBe(true);
    expect(isPaletteCombo(ev({ key: "k", ctrlKey: true }))).toBe(true);
    expect(isPaletteCombo(ev({ key: "K", ctrlKey: true }))).toBe(true);
  });
  it("rejects plain K and other modifiers", () => {
    expect(isPaletteCombo(ev({ key: "k" }))).toBe(false);
    expect(isPaletteCombo(ev({ key: "k", ctrlKey: true, shiftKey: true }))).toBe(false);
    expect(isPaletteCombo(ev({ key: "k", metaKey: true, altKey: true }))).toBe(false);
    expect(isPaletteCombo(ev({ key: "j", ctrlKey: true }))).toBe(false);
  });
});

describe("useShortcuts", () => {
  afterEach(() => {
    vi.useRealTimers();
    document.body.innerHTML = "";
  });

  const press = (key: string, init: KeyboardEventInit = {}, target: Element = document.body) =>
    fireEvent.keyDown(target, { key, ...init });

  it("fires the palette on ⌘K and Ctrl+K, even while typing", () => {
    const h = handlers();
    renderHook(() => useShortcuts(true, h));
    press("k", { metaKey: true });
    press("k", { ctrlKey: true });
    document.body.innerHTML = "<input />";
    press("k", { ctrlKey: true }, document.querySelector("input")!);
    expect(h.onPalette).toHaveBeenCalledTimes(3);
  });

  it("prevents the browser's own ⌘K", () => {
    renderHook(() => useShortcuts(true, handlers()));
    const notCancelled = fireEvent.keyDown(document.body, { key: "k", ctrlKey: true });
    expect(notCancelled).toBe(false);
  });

  it("maps /, ?, g a and g c", () => {
    const h = handlers();
    renderHook(() => useShortcuts(true, h));
    press("/");
    expect(h.onSearch).toHaveBeenCalledTimes(1);
    press("?", { shiftKey: true });
    expect(h.onHelp).toHaveBeenCalledTimes(1);
    press("g");
    press("a");
    expect(h.onGo).toHaveBeenLastCalledWith("apps");
    press("g");
    press("c");
    expect(h.onGo).toHaveBeenLastCalledWith("credentials");
    expect(h.onGo).toHaveBeenCalledTimes(2);
  });

  it("ignores a bare a or c, and g followed by another key", () => {
    const h = handlers();
    renderHook(() => useShortcuts(true, h));
    press("a");
    press("c");
    press("g");
    press("x");
    press("a");
    expect(h.onGo).not.toHaveBeenCalled();
  });

  it("forgets a g after the timeout", () => {
    vi.useFakeTimers();
    const h = handlers();
    renderHook(() => useShortcuts(true, h));
    press("g");
    vi.advanceTimersByTime(SEQUENCE_TIMEOUT_MS + 1);
    press("a");
    expect(h.onGo).not.toHaveBeenCalled();
  });

  it.each(["<input />", "<textarea></textarea>", "<select><option>a</option></select>", "<div contenteditable='true'></div>"])(
    "never fires single keys while typing in %s",
    (html) => {
      const h = handlers();
      renderHook(() => useShortcuts(true, h));
      document.body.innerHTML = html;
      const el = document.body.firstElementChild!;
      press("/", {}, el);
      press("?", { shiftKey: true }, el);
      press("g", {}, el);
      press("a", {}, el);
      expect(h.onSearch).not.toHaveBeenCalled();
      expect(h.onHelp).not.toHaveBeenCalled();
      expect(h.onGo).not.toHaveBeenCalled();
    },
  );

  it("doesn't let typing complete a g sequence", () => {
    const h = handlers();
    renderHook(() => useShortcuts(true, h));
    document.body.innerHTML = "<input />";
    press("g");
    press("a", {}, document.querySelector("input")!);
    press("a");
    expect(h.onGo).not.toHaveBeenCalled();
  });

  it.each([{ ctrlKey: true }, { metaKey: true }, { altKey: true }])(
    "never fires single keys with modifiers %o",
    (mods) => {
      const h = handlers();
      renderHook(() => useShortcuts(true, h));
      press("/", mods);
      press("?", { shiftKey: true, ...mods });
      press("g", mods);
      press("a", mods);
      expect(h.onSearch).not.toHaveBeenCalled();
      expect(h.onHelp).not.toHaveBeenCalled();
      expect(h.onGo).not.toHaveBeenCalled();
    },
  );

  it("ignores key repeats, composition and handled events", () => {
    const h = handlers();
    renderHook(() => useShortcuts(true, h));
    press("/", { repeat: true });
    press("/", { isComposing: true });
    const ev = new KeyboardEvent("keydown", { key: "/", bubbles: true, cancelable: true });
    ev.preventDefault();
    document.body.dispatchEvent(ev);
    expect(h.onSearch).not.toHaveBeenCalled();
  });

  it("leaves single keys to an open dialog or menu", () => {
    const h = handlers();
    renderHook(() => useShortcuts(true, h));
    document.body.innerHTML = "<div role='dialog' aria-modal='true'><button>ok</button></div>";
    press("/", {}, document.querySelector("button")!);
    press("?", { shiftKey: true });
    document.body.innerHTML = "<div class='MuiModal-root'><ul role='menu'></ul></div>";
    press("g");
    press("a");
    expect(h.onSearch).not.toHaveBeenCalled();
    expect(h.onHelp).not.toHaveBeenCalled();
    expect(h.onGo).not.toHaveBeenCalled();
    // a closed (hidden) modal doesn't count
    document.body.innerHTML = "<div class='MuiModal-root MuiModal-hidden'></div>";
    press("/");
    expect(h.onSearch).toHaveBeenCalledTimes(1);
  });

  it("does nothing while disabled, and stops on unmount", () => {
    const h = handlers();
    const { rerender, unmount } = renderHook(({ on }) => useShortcuts(on, h), {
      initialProps: { on: false },
    });
    press("/");
    press("k", { ctrlKey: true });
    expect(h.onSearch).not.toHaveBeenCalled();
    expect(h.onPalette).not.toHaveBeenCalled();
    rerender({ on: true });
    press("/");
    expect(h.onSearch).toHaveBeenCalledTimes(1);
    unmount();
    press("/");
    expect(h.onSearch).toHaveBeenCalledTimes(1);
  });

  it("calls the latest handlers", () => {
    const first = handlers();
    const second = handlers();
    const { rerender } = renderHook(({ h }) => useShortcuts(true, h), { initialProps: { h: first } });
    rerender({ h: second });
    press("/");
    expect(first.onSearch).not.toHaveBeenCalled();
    expect(second.onSearch).toHaveBeenCalled();
  });
});

describe("requestAppsSearch", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("lets a listener take the request", () => {
    const listener = (e: Event) => e.preventDefault();
    window.addEventListener(APPS_SEARCH_EVENT, listener);
    expect(requestAppsSearch()).toBe(true);
    window.removeEventListener(APPS_SEARCH_EVENT, listener);
  });

  it("focuses and selects the data-shortcut field", () => {
    document.body.innerHTML = "<input data-shortcut='apps-search' value='old' />";
    const input = document.querySelector("input")!;
    expect(requestAppsSearch()).toBe(true);
    expect(input).toHaveFocus();
    expect(input.selectionStart).toBe(0);
    expect(input.selectionEnd).toBe(3);
  });

  it("reports when the page has no search", () => {
    expect(requestAppsSearch()).toBe(false);
  });
});

describe("focusWhenPresent", () => {
  beforeEach(() => {
    document.body.innerHTML = "";
  });

  it("focuses an element that's already there", () => {
    document.body.innerHTML = "<input id='x' />";
    focusWhenPresent("#x");
    expect(document.getElementById("x")).toHaveFocus();
  });

  it("waits for the element to appear", async () => {
    focusWhenPresent("#later");
    const input = document.createElement("input");
    input.id = "later";
    await act(async () => {
      document.body.appendChild(input);
      await Promise.resolve();
    });
    expect(input).toHaveFocus();
  });

  it("gives up after the timeout", async () => {
    vi.useFakeTimers();
    focusWhenPresent("#never", 100);
    vi.advanceTimersByTime(200);
    vi.useRealTimers();
    const input = document.createElement("input");
    input.id = "never";
    await act(async () => {
      document.body.appendChild(input);
      await Promise.resolve();
    });
    expect(input).not.toHaveFocus();
  });
});

describe("useIsMac", () => {
  it("reads the platform", () => {
    const spy = vi.spyOn(navigator, "platform", "get").mockReturnValue("MacIntel");
    const Probe = () => <span>{useIsMac() ? "mac" : "other"}</span>;
    const { container, unmount } = render(<Probe />);
    expect(container.textContent).toBe("mac");
    unmount();
    spy.mockReturnValue("Linux x86_64");
    const second = render(<Probe />);
    expect(second.container.textContent).toBe("other");
    spy.mockRestore();
  });
});
