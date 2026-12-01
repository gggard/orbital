import { expect, test, type Page } from "@playwright/test";

// Screenshots for docs/ADMIN.md, "Monitoring": Orbital's Grafana dashboard
// and its alerting rules in Prometheus, on the demo traffic of
// ../e2e/monitoring_demo.py (which runs this and passes the addresses).
// Only playwright.monitoring.config.ts runs it.

const OUT = "../docs/images";
const GRAFANA = process.env.GRAFANA_URL ?? "";
const PROMETHEUS = process.env.PROMETHEUS_URL ?? "";

async function grafanaLogin(page: Page) {
  const r = await page.request.post(`${GRAFANA}/login`, {
    data: { user: "admin", password: "admin" },
  });
  expect(r.ok()).toBeTruthy();
}

async function dashboardLoaded(page: Page) {
  // every panel has rendered (no loading bars) and the stats show values
  await expect(page.getByText("Apps running").first()).toBeVisible();
  await page.waitForLoadState("networkidle");
  await expect(page.locator('[aria-label="Panel loading bar"]')).toHaveCount(0);
  await page.waitForTimeout(1500); // the charts' entry animation
}

test.skip(
  !GRAFANA || !PROMETHEUS,
  "run by e2e/monitoring_demo.py --screenshots",
);

test("monitoring screenshots", async ({ page }) => {
  await grafanaLogin(page);

  // the whole dashboard, every row expanded and rendered
  await page.setViewportSize({ width: 1600, height: 1900 });
  await page.goto(
    `${GRAFANA}/d/orbital/orbital?orgId=1&from=now-30m&to=now&kiosk&theme=light`,
  );
  await dashboardLoaded(page);
  await page.screenshot({
    path: `${OUT}/monitoring-grafana-dashboard.png`,
    animations: "disabled",
  });

  // the top of it, as the section's first picture
  await page.setViewportSize({ width: 1600, height: 560 });
  await page.goto(
    `${GRAFANA}/d/orbital/orbital?orgId=1&from=now-30m&to=now&kiosk&theme=light`,
  );
  await dashboardLoaded(page);
  await page.screenshot({
    path: `${OUT}/monitoring-grafana-overview.png`,
    animations: "disabled",
  });

  // the alerting rules, loaded and evaluated by Prometheus
  await page.setViewportSize({ width: 1400, height: 900 });
  await page.goto(`${PROMETHEUS}/alerts?search=orbital`);
  await expect(page.getByText("OrbitalReconcilerStalled")).toBeVisible();
  await page.waitForTimeout(1000); // (the page polls: never network-idle)
  await page.screenshot({
    path: `${OUT}/monitoring-prometheus-alerts.png`,
    animations: "disabled",
  });
});
