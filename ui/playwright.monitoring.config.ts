import { defineConfig, devices } from "@playwright/test";

// The monitoring screenshots (screenshots/monitoring.spec.ts): Grafana with
// Orbital's dashboard and Prometheus with its alerting rules, as started by
// ../e2e/monitoring_demo.py --screenshots (`make docs-screenshots-monitoring`),
// which passes their addresses. Written to ../docs/images.

export default defineConfig({
  testDir: "./screenshots",
  testMatch: "monitoring.spec.ts",
  workers: 1,
  retries: 0,
  reporter: "list",
  timeout: 180_000,
  expect: { timeout: 60_000 },
  use: {
    ...devices["Desktop Chrome"],
    viewport: { width: 1600, height: 1000 },
    deviceScaleFactor: 1.5,
    colorScheme: "light",
    locale: "en-US",
    timezoneId: "UTC",
  },
});
