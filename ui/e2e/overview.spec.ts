import { expect, test, type Page } from "@playwright/test";
import { createAppViaApi, uniqueSlug, waitForAppState } from "./helpers";

// The apps overview (UI-SPEC §3.1): the segmented state filter, the "Needs
// attention" section and its failed card, and the filters, sort and view
// kept in the URL. The control plane is shared with the other tests, so each
// test narrows the page to its own apps with the search field.

const search = (page: Page) =>
  page.getByRole("textbox", { name: "Filter apps by name, repository or tag" });
const segment = (page: Page, name: string) =>
  page.getByRole("group", { name: "Filter by state" }).getByRole("button", {
    name: new RegExp(`^${name} \\d+$`),
  });
const cardTitles = (page: Page) => page.getByRole("heading", { level: 3 });

/** A running app, and one whose rebuild on the "broken" branch failed while
 * its first build still serves. */
async function runningAndFailed(page: Page, prefix: string) {
  const request = page.request;
  const ok = await createAppViaApi(request, {
    slug: uniqueSlug(`${prefix}-ok`),
    repo_url: "https://github.com/acme/ok",
    tags: ["e2e-overview"],
  });
  const bad = await createAppViaApi(request, {
    slug: uniqueSlug(`${prefix}-bad`),
    repo_url: "https://github.com/acme/bad",
  });
  await waitForAppState(request, ok.id, "running");
  await waitForAppState(request, bad.id, "running");
  const patch = await request.patch(`/api/v1/apps/${bad.id}`, { data: { branch: "broken" } });
  expect(patch.ok(), await patch.text()).toBe(true);
  await waitForAppState(request, bad.id, "build_failed");
  return { ok, bad };
}

test.describe("apps overview", () => {
  test("filters by state, and the URL keeps the filter through reload and back", async ({
    page,
  }) => {
    const prefix = uniqueSlug("ov");
    const { ok, bad } = await runningAndFailed(page, prefix);

    await page.goto("/");
    await search(page).fill(prefix);
    await expect(page).toHaveURL(new RegExp(`\\?q=${prefix}`));
    await expect(segment(page, "All")).toHaveAccessibleName("All 2");
    await expect(segment(page, "Failed")).toHaveAccessibleName("Failed 1");
    await expect(segment(page, "Sleeping")).toHaveAccessibleName("Sleeping 0");
    await expect(page.getByRole("heading", { name: "Needs attention · 1" })).toBeVisible();
    await expect(cardTitles(page)).toHaveText([bad.slug, ok.slug]);

    await segment(page, "Running").click();
    await expect(segment(page, "Running")).toHaveAttribute("aria-pressed", "true");
    await expect(page).toHaveURL(/state=running/);
    await expect(cardTitles(page)).toHaveText([ok.slug]);

    await page.reload();
    await expect(search(page)).toHaveValue(prefix);
    await expect(segment(page, "Running")).toHaveAttribute("aria-pressed", "true");
    await expect(cardTitles(page)).toHaveText([ok.slug]);

    await segment(page, "Failed").click();
    await expect(cardTitles(page)).toHaveText([bad.slug]);
    await page.goBack();
    await expect(page).toHaveURL(/state=running/);
    await expect(cardTitles(page)).toHaveText([ok.slug]);
    await page.goBack(); // before the state filter: the search only
    await expect(cardTitles(page)).toHaveText([bad.slug, ok.slug]);
  });

  test("a failed card shows the error, what still serves, its build log and Redeploy", async ({
    page,
  }) => {
    const prefix = uniqueSlug("fc");
    const { bad } = await runningAndFailed(page, prefix);
    const served: string = (await (await page.request.get(`/api/v1/apps/${bad.id}`)).json())
      .current_commit;

    await page.goto(`/?q=${prefix}&state=failed`);
    const failed = page.getByTestId("attention-card").filter({ hasText: bad.slug });
    await expect(failed.getByTestId("app-error")).toContainText("pip install failed");
    await expect(failed.getByText("still serving")).toContainText(served.slice(0, 7));

    await failed.getByRole("button", { name: "Redeploy" }).click();
    await expect(page.getByText(`redeploying ${bad.slug}`)).toBeVisible();
    // the rebuild runs on the same broken branch and fails again
    await waitForAppState(page.request, bad.id, "build_failed");

    await failed.getByRole("link", { name: "View build log" }).click();
    await expect(page).toHaveURL(new RegExp(`/apps/${bad.id}\\?tab=builds$`));
    await expect(page.getByRole("heading", { name: bad.slug })).toBeVisible();
  });

  test("a queued app waits in Needs attention with no stage started", async ({ page }) => {
    // the simulated reconciler never touches apps named frozen*
    const app = await createAppViaApi(page.request, {
      slug: uniqueSlug("frozen-ov"),
      repo_url: "https://github.com/acme/frozen",
    });
    await page.goto(`/?q=${app.slug}`);
    const card = page.getByTestId("attention-card");
    await expect(card.getByText("queued")).toBeVisible();
    await expect(card.getByRole("listitem", { name: "Fetch: not started" })).toBeVisible();
    await expect(card.getByRole("link", { name: "Follow build log" })).toHaveAttribute(
      "href",
      `/apps/${app.id}?tab=builds`,
    );
  });

  test("keeps the sort, the owner and tag filters and the view in the URL", async ({ page }) => {
    const prefix = uniqueSlug("srt");
    await runningAndFailed(page, prefix);
    await page.goto(`/?q=${prefix}`);

    await page.getByRole("button", { name: "Tags: any" }).click();
    await page.getByRole("menuitemcheckbox", { name: "e2e-overview" }).click();
    await page.keyboard.press("Escape");
    await expect(page).toHaveURL(/tag=e2e-overview/);
    await expect(cardTitles(page)).toHaveCount(1);

    await page.getByRole("button", { name: "Sort: Needs attention first" }).click();
    await page.getByRole("menuitemradio", { name: "Name" }).click();
    await expect(page).toHaveURL(/sort=name/);
    await expect(page.getByRole("heading", { name: "Running and sleeping · 1" })).toBeVisible();

    await page.getByRole("button", { name: "table", exact: true }).click();
    await expect(page).toHaveURL(/view=table/);
    await page.reload();
    await expect(page.getByRole("table")).toBeVisible();
    await expect(page.getByRole("button", { name: "Sort: Name" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Tags: e2e-overview" })).toBeVisible();
    await expect(page.getByRole("row")).toHaveCount(2); // the header and one app
  });
});
