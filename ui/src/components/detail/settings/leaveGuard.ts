// Leaving the Settings tab with unsaved changes (issue #405). While the form
// has changes, SettingsTab registers a guard here; it asks before:
//   - closing or reloading the page (beforeunload),
//   - following an in-app link (a click on <a href> inside the console),
//   - switching the app page's tabs (a click on an element with role="tab"),
// by intercepting those clicks in the capture phase, before React sees them,
// so the page that holds the tabs needs no change. Code that leaves the tab
// some other way (a button that calls setTab or router.push) calls
// guardedLeave(proceed) first: proceed runs at once without unsaved changes,
// or after the user chooses to discard them.

type Guard = (proceed: () => void) => void;

let guard: Guard | null = null;

/** Set (or clear, with null) the guard; SettingsTab's useLeaveGuard does. */
export function setLeaveGuard(g: Guard | null): void {
  guard = g;
}

/** Whether a settings form has unsaved changes. */
export function hasUnsavedSettings(): boolean {
  return guard !== null;
}

/** Run `proceed` now, or once the user has agreed to discard unsaved changes. */
export function guardedLeave(proceed: () => void): void {
  if (guard) guard(proceed);
  else proceed();
}

/** The element a click leaves the tab through, if it does: another tab, or
 *  a link to another page of the console. */
export function leavingTarget(target: EventTarget | null): HTMLElement | null {
  if (!(target instanceof Element)) return null;
  const tab = target.closest<HTMLElement>('[role="tab"]');
  if (tab) return tab.getAttribute("aria-selected") === "true" ? null : tab;
  const link = target.closest<HTMLAnchorElement>("a[href]");
  if (!link) return null;
  if (link.target === "_blank" || link.hasAttribute("download")) return null;
  const href = link.getAttribute("href") ?? "";
  if (href.startsWith("#")) return null;
  try {
    if (new URL(link.href, window.location.href).origin !== window.location.origin) return null;
  } catch {
    return null;
  }
  return link;
}
