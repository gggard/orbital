import { expect, test } from "@playwright/test";
import { createAppViaApi, expectRunning, uniqueSlug } from "./helpers";

// Regression test for #300: on SQLite the API served timestamps without a UTC
// offset ("2026-11-28T23:17:50"), which browsers parse as *local* time, so
// the console showed shifted times to anyone outside UTC. The viewer here is
// in India (UTC+5:30, no DST), where such a shift can't go unnoticed.
const TIMEZONE = "Asia/Kolkata";
test.use({ timezoneId: TIMEZONE, locale: "en-US" });

const OFFSET = /(Z|[+-]\d\d:\d\d)$/;

/** What the console should show for `iso`: the instant, in the viewer's zone. */
const local = (iso: string) => new Date(iso).toLocaleString("en-US", { timeZone: TIMEZONE });

test.beforeEach(async ({ page }) => {
  await page.goto("/");
  // the browser really is at UTC+5:30 (it may report the zone as "Asia/Calcutta")
  expect(await page.evaluate(() => new Date().getTimezoneOffset())).toBe(-330);
});

test("token timestamps render in the viewer's timezone", async ({ page, request }) => {
  const name = uniqueSlug("tz");
  const res = await request.post("/api/v1/me/tokens", { data: { name, ttl_days: 3 } });
  expect(res.status()).toBe(201);
  const { created_at, expires_at } = await res.json();
  expect(created_at).toMatch(OFFSET);
  expect(expires_at).toMatch(OFFSET);
  expect(local(created_at)).not.toBe(
    new Date(created_at).toLocaleString("en-US", { timeZone: "UTC" }),
  );

  await page.goto("/tokens");
  const cells = page.getByRole("row").filter({ hasText: name }).getByRole("cell");
  await expect(cells.nth(1)).toHaveText(local(created_at));
  await expect(cells.nth(2)).toHaveText(local(expires_at));
});

test("app timestamps render in the viewer's timezone", async ({ page, request }) => {
  const app = await createAppViaApi(request, {
    slug: uniqueSlug("tz"),
    repo_url: "https://github.com/acme/tz",
  });
  expect(app.created_at).toMatch(OFFSET);

  await page.goto(`/apps/${app.id}`);
  await expectRunning(page);
  const fresh = await (await request.get(`/api/v1/apps/${app.id}`)).json();
  const builds: { id: string; created_at: string; finished_at: string }[] = await (
    await request.get(`/api/v1/apps/${app.id}/builds`)
  ).json();
  const build = builds.find((b) => b.id === fresh.current_build_id)!;
  for (const iso of [fresh.created_at, build.created_at, build.finished_at]) {
    expect(iso).toMatch(OFFSET);
  }

  // Overview: times are <Time>s, relative text over the instant in UTC; a
  // time parsed as local would sit 5:30 off in `dateTime` and the tooltip
  const instant = (iso: string) => new Date(iso).toISOString();
  const created = page
    .locator(".MuiCard-root")
    .filter({ has: page.getByRole("heading", { name: "Source" }) })
    .getByText(/^Created/)
    .locator("time");
  await expect(created).toHaveAttribute("datetime", instant(fresh.created_at));
  await expect(created).toHaveText(/just now|min ago/);
  const deploy = page.getByTestId("recent-deploy").first().locator("time");
  await expect(deploy).toHaveAttribute("datetime", instant(build.created_at));
  await deploy.hover();
  await expect(page.getByRole("tooltip")).toHaveText(
    `${instant(build.created_at).slice(0, 19).replace("T", " ")} UTC`,
  );
});
