// Console keyboard shortcuts (issue #402): ⌘K / Ctrl+K toggles the jump
// palette; `/` focuses the apps search; `g a` and `g c` go to the apps and
// credentials pages; `?` opens the shortcuts help. The single keys never fire
// while the user types (inputs, textareas, selects, contenteditable), with
// Ctrl, ⌘ or Alt held, or while a modal dialog is open.
"use client";

import { useEffect, useRef, useSyncExternalStore } from "react";

/** The apps page's search field carries `data-shortcut="apps-search"`. */
export const APPS_SEARCH_SELECTOR = '[data-shortcut="apps-search"]';

/** Dispatched (cancelable, on `window`) when `/` asks for the apps search.
 *  A page that focuses its search itself listens and calls
 *  `preventDefault()`; otherwise the element matching
 *  `APPS_SEARCH_SELECTOR` gets focus. */
export const APPS_SEARCH_EVENT = "orbital:focus-apps-search";

/** How long the second key of a `g` sequence may follow the first. */
export const SEQUENCE_TIMEOUT_MS = 1500;

/** The shortcuts, as the help dialog lists them. `mod` reads ⌘ or Ctrl. */
export const SHORTCUTS: readonly { readonly keys: readonly string[]; readonly label: string }[] = [
  { keys: ["mod", "K"], label: "Jump to an app or page" },
  { keys: ["/"], label: "Search the apps" },
  { keys: ["g", "a"], label: "Go to apps" },
  { keys: ["g", "c"], label: "Go to credentials" },
  { keys: ["?"], label: "Show keyboard shortcuts" },
];

/** Whether keys typed here are text: inputs (but not buttons, checkboxes…),
 *  textareas, selects and contenteditable elements. */
export function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable) return true;
  const editable = target.closest("[contenteditable]");
  if (editable && editable.getAttribute("contenteditable") !== "false") return true;
  if (target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement) return true;
  if (target instanceof HTMLInputElement) {
    const nonText = ["button", "checkbox", "radio", "submit", "reset", "range", "color", "file", "image"];
    return !nonText.includes(target.type);
  }
  return target.getAttribute("role") === "combobox" || target.getAttribute("role") === "textbox";
}

function isMacPlatform(): boolean {
  if (typeof navigator === "undefined") return false;
  const nav = navigator as Navigator & { userAgentData?: { platform?: string } };
  const platform = nav.userAgentData?.platform ?? nav.platform ?? "";
  return /mac|iphone|ipad|ipod/i.test(platform);
}

const noSubscribe = () => () => {};

/** Whether the shortcut modifier is ⌘ (Apple platforms) rather than Ctrl.
 *  False during server rendering and hydration, so the markup matches. */
export function useIsMac(): boolean {
  return useSyncExternalStore(noSubscribe, isMacPlatform, () => false);
}

/** ⌘K on Apple platforms, Ctrl+K elsewhere (either is accepted anywhere). */
export function isPaletteCombo(e: KeyboardEvent): boolean {
  return (
    e.key.toLowerCase() === "k" && (e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey
  );
}

/** Marks the shortcuts' own dialogs (palette, help), which track their open
 *  state themselves: while one closes, its fading modal mustn't block a key. */
export const OWN_DIALOG_ATTR = "data-shortcuts-dialog";

/** Whether another dialog, menu or popover (any MUI modal) is open: its own
 *  keys win. */
export function modalOpen(): boolean {
  const open = document.querySelectorAll(
    '.MuiModal-root:not(.MuiModal-hidden), [role="dialog"][aria-modal="true"]',
  );
  return Array.from(open).some((el) => !el.closest(`[${OWN_DIALOG_ATTR}]`));
}

/** Focus the element `selector` names now, or as soon as it appears (after
 *  a navigation), giving up after `timeoutMs`. */
export function focusWhenPresent(selector: string, timeoutMs = 3000): () => void {
  const tryFocus = () => {
    const el = document.querySelector<HTMLElement>(selector);
    if (!el) return false;
    el.focus();
    if (el instanceof HTMLInputElement) el.select();
    return true;
  };
  if (tryFocus()) return () => {};
  const observer = new MutationObserver(() => {
    if (tryFocus()) stop();
  });
  const timer = window.setTimeout(() => stop(), timeoutMs);
  function stop() {
    observer.disconnect();
    window.clearTimeout(timer);
  }
  observer.observe(document.body, { childList: true, subtree: true });
  return stop;
}

/** Ask the apps page to focus its search: the event first, then the
 *  `data-shortcut` element. Returns whether the page took it. */
export function requestAppsSearch(): boolean {
  const event = new CustomEvent(APPS_SEARCH_EVENT, { cancelable: true });
  if (!window.dispatchEvent(event)) return true;
  const el = document.querySelector<HTMLElement>(APPS_SEARCH_SELECTOR);
  if (!el) return false;
  el.focus();
  if (el instanceof HTMLInputElement) el.select();
  return true;
}

export interface ShortcutHandlers {
  /** ⌘K / Ctrl+K: fires even while typing (it's a modifier combo). */
  readonly onPalette: () => void;
  readonly onSearch: () => void;
  readonly onGo: (page: "apps" | "credentials") => void;
  readonly onHelp: () => void;
}

/** Listen for the console's shortcuts on `window` while `enabled`. */
/** The key after `g`: `a` goes to Apps, `c` to Credentials. */
function secondKey(e: KeyboardEvent, handlers: ShortcutHandlers): void {
  const target = GO_KEYS.get(e.key);
  if (!target) return;
  e.preventDefault();
  handlers.onGo(target);
}

const GO_KEYS = new Map<string, "apps" | "credentials">([
  ["a", "apps"],
  ["c", "credentials"],
]);

/** `/` focuses the apps search, `?` opens the shortcuts sheet. */
function singleKey(e: KeyboardEvent, handlers: ShortcutHandlers): void {
  if (e.key === "/" && !e.shiftKey) {
    e.preventDefault();
    handlers.onSearch();
  } else if (e.key === "?") {
    e.preventDefault();
    handlers.onHelp();
  }
}

export function useShortcuts(enabled: boolean, handlers: ShortcutHandlers): void {
  const ref = useRef(handlers);
  useEffect(() => {
    ref.current = handlers;
  });

  useEffect(() => {
    if (!enabled) return;
    let pendingG = 0; // time the `g` of a sequence was pressed, or 0

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing || e.repeat) return;
      if (isPaletteCombo(e)) {
        e.preventDefault();
        ref.current.onPalette();
        return;
      }
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (isTypingTarget(e.target) || modalOpen()) {
        pendingG = 0;
        return;
      }
      const now = Date.now();
      const inSequence = pendingG > 0 && now - pendingG <= SEQUENCE_TIMEOUT_MS;
      pendingG = 0;
      if (inSequence) {
        secondKey(e, ref.current);
      } else if (e.key === "g" && !e.shiftKey) {
        pendingG = now;
      } else {
        singleKey(e, ref.current);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [enabled]);
}
