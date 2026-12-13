import { defineConfig, devices } from "@playwright/test";

// The documentation screenshots (screenshots/*.spec.ts): the built console
// against the local platform in demo mode (../e2e/local_platform.py --demo:
// realistic commits, logs, metrics and a named user), written to
// ../docs/images. `make docs-screenshots` builds the console and runs this;
// see docs/DEVELOPMENT.md, "Documentation screenshots". Not part of the test
// suite: own ports, so it can run next to `npm run e2e`.

const CONTROL_PLANE_PORT = Number(
  process.env.ORBITAL_SCREENSHOTS_CONTROL_PLANE_PORT ?? 8766,
);
const CONSOLE_PORT = Number(
  process.env.ORBITAL_SCREENSHOTS_CONSOLE_PORT ?? 3101,
);
const PYTHON = process.env.ORBITAL_E2E_PYTHON ?? "../.venv/bin/python";
// what the pictures show as the console's address (webhook URLs are built
// from it): the browser resolves it to the local console server
export const CONSOLE_HOST = "orbital.example.com";
export const CONSOLE_URL = `http://127.0.0.1:${CONSOLE_PORT}`;

export default defineConfig({
  testDir: "./screenshots",
  // playwright.monitoring.config.ts, playwright.film.config.ts
  testIgnore: ["monitoring.spec.ts", "film.spec.ts"],
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: "list",
  timeout: 120_000,
  expect: { timeout: 30_000 },
  use: {
    ...devices["Desktop Chrome"],
    baseURL: `http://${CONSOLE_HOST}`,
    launchOptions: {
      args: [
        `--host-resolver-rules=MAP ${CONSOLE_HOST} 127.0.0.1:${CONSOLE_PORT}`,
      ],
    },
    viewport: { width: 1280, height: 800 },
    deviceScaleFactor: 1.5,
    colorScheme: "light",
    locale: "en-US",
    timezoneId: "UTC",
    trace: "retain-on-failure",
  },
  webServer: [
    {
      command: `${PYTHON} ../e2e/local_platform.py --demo --port ${CONTROL_PLANE_PORT}`,
      url: `http://127.0.0.1:${CONTROL_PLANE_PORT}/healthz`,
      reuseExistingServer: false,
      gracefulShutdown: { signal: "SIGTERM", timeout: 10_000 },
      timeout: 60_000,
    },
    {
      command:
        "cp -r .next/static .next/standalone/.next/ && cp -r public .next/standalone/ && " +
        "node .next/standalone/server.js",
      url: `http://127.0.0.1:${CONSOLE_PORT}/`,
      env: {
        PORT: String(CONSOLE_PORT),
        HOSTNAME: "127.0.0.1",
        CONTROL_PLANE_URL: `http://127.0.0.1:${CONTROL_PLANE_PORT}`,
      },
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
});
