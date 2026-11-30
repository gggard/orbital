import { defineConfig, devices } from "@playwright/test";

// Browser end-to-end tests of the built console (e2e/*.spec.ts) against a
// real control plane whose Kubernetes side is simulated
// (../e2e/local_platform.py, shared with the CLI's local e2e tier).
// `make ui-e2e` builds the console and runs them; see docs/DEVELOPMENT.md.

const CONTROL_PLANE_PORT = Number(process.env.ORBITAL_E2E_CONTROL_PLANE_PORT ?? 8765);
const CONSOLE_PORT = Number(process.env.ORBITAL_E2E_CONSOLE_PORT ?? 3100);
// the dev virtualenv (`make install`), which has the control plane
const PYTHON = process.env.ORBITAL_E2E_PYTHON ?? "../.venv/bin/python";

export default defineConfig({
  testDir: "./e2e",
  // one shared control plane: run serially; each test makes its own apps/tokens
  fullyParallel: false,
  workers: 1,
  forbidOnly: !!process.env.CI,
  retries: 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  timeout: 60_000,
  expect: { timeout: 15_000 },
  use: {
    ...devices["Desktop Chrome"],
    baseURL: `http://127.0.0.1:${CONSOLE_PORT}`,
    locale: "en-US",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  webServer: [
    {
      command: `${PYTHON} ../e2e/local_platform.py --port ${CONTROL_PLANE_PORT}`,
      url: `http://127.0.0.1:${CONTROL_PLANE_PORT}/healthz`,
      reuseExistingServer: !process.env.CI,
      gracefulShutdown: { signal: "SIGTERM", timeout: 10_000 },
      timeout: 60_000,
    },
    {
      // the standalone server, as in the console image (ui/Dockerfile);
      // needs `npm run build` first
      command:
        "cp -r .next/static .next/standalone/.next/ && cp -r public .next/standalone/ && " +
        "node .next/standalone/server.js",
      url: `http://127.0.0.1:${CONSOLE_PORT}/`,
      env: {
        PORT: String(CONSOLE_PORT),
        HOSTNAME: "127.0.0.1",
        CONTROL_PLANE_URL: `http://127.0.0.1:${CONTROL_PLANE_PORT}`,
      },
      reuseExistingServer: !process.env.CI,
      timeout: 60_000,
    },
  ],
});
