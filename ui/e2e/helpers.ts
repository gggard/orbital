import { expect, type APIRequestContext, type Locator, type Page } from "@playwright/test";

/** A slug no other test (or earlier local run) has used. */
export const uniqueSlug = (prefix: string) =>
  `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;

/** The app's state chip in the detail page header. */
export const stateChip = (page: Page) => page.getByTestId("app-state");

export async function expectRunning(page: Page) {
  // the simulated reconciler gets there in a few ticks; the page polls every 4 s
  await expect(stateChip(page)).toHaveText("running", { timeout: 30_000 });
}

/** The settings card titled `title`. */
export const card = (page: Page, title: string): Locator =>
  page.locator(".MuiCard-root").filter({ has: page.getByRole("heading", { name: title }) });

export async function openTab(page: Page, name: string) {
  await page.getByRole("tab", { name, exact: true }).click();
  await expect(page.getByRole("tab", { name, exact: true })).toHaveAttribute(
    "aria-selected",
    "true",
  );
}

/** A section of the app's Settings tab (issue #405), by its title. */
export const settingsSection = (page: Page, title: string): Locator =>
  page.getByRole("region", { name: title, exact: true });

/** The Settings tab's floating "unsaved changes" bar. */
export const unsavedBar = (page: Page): Locator =>
  page.getByRole("region", { name: "Unsaved changes" });

/** Create an app through the API (through the console's proxy). */
export async function createAppViaApi(
  request: APIRequestContext,
  body: Record<string, unknown>,
): Promise<{ id: string; slug: string; created_at: string }> {
  const res = await request.post("/api/v1/apps", { data: body });
  expect(res.status(), await res.text()).toBe(201);
  return res.json();
}

/** Waits until the API reports the app in `state` (the simulated reconciler
 * moves on every 0.3 s). */
export async function waitForAppState(request: APIRequestContext, id: string, state: string) {
  await expect
    .poll(async () => (await (await request.get(`/api/v1/apps/${id}`)).json()).state, {
      timeout: 30_000,
    })
    .toBe(state);
}

/** Run an action of the app page's overflow menu ("More actions"). */
export async function appAction(page: Page, name: string | RegExp) {
  await page.getByRole("button", { name: "More actions" }).click();
  await page.getByRole("menuitem", { name }).click();
}
