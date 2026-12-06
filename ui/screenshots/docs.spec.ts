import {
  expect,
  test,
  type APIRequestContext,
  type Locator,
  type Page,
} from "@playwright/test";
import { generateKeyPairSync } from "node:crypto";
import {
  createAppViaApi,
  openTab,
  settingsSection,
  stateChip,
  unsavedBar,
} from "../e2e/helpers";
import { CONSOLE_URL } from "../playwright.screenshots.config";

// Screenshots for docs/USER.md, the README and the landing page
// (docs/index.html), taken from the real console on the demo platform
// (playwright.screenshots.config.ts). Regenerate with `make docs-screenshots`;
// the file names are referenced from the docs, so keep them stable.

const OUT = "../docs/images";

async function shot(
  target: Page | Locator,
  name: string,
  opts: { fullPage?: boolean } = {},
) {
  await target.screenshot({
    path: `${OUT}/${name}.png`,
    animations: "disabled",
    caret: "hide",
    ...("goto" in target ? { fullPage: opts.fullPage ?? false } : {}),
  });
}

// the demo's apps that don't settle on running (e2e/local_platform.py,
// SimulatedReconciler): a branch whose builds fail, one whose build runs on
const FAILING_BRANCH = "pandas-3";
const SLOW_BRANCH = "prophet";
const UNSETTLED: Record<string, string> = {
  "pipeline-health": "build_failed",
  "demand-forecast": "building",
};

type ApiApp = { id: string; slug: string; state: string };

/** Waits until every app is running, but the demo's failing and building
 * ones (once they're set up) in their state. */
async function allRunning(request: APIRequestContext) {
  await expect
    .poll(async () => {
      const apps: ApiApp[] = await (await request.get("/api/v1/apps")).json();
      return (
        apps.length > 0 &&
        apps.every((a) => a.state === "running" || a.state === UNSETTLED[a.slug])
      );
    })
    .toBe(true);
}

/** Waits for the app to reach `state` through the API. */
async function reach(request: APIRequestContext, id: string, state: string) {
  await expect
    .poll(async () => ((await (await request.get(`/api/v1/apps/${id}`)).json()) as ApiApp).state)
    .toBe(state);
}

/** Waits for `count` succeeded builds of the app. */
async function succeededBuilds(request: APIRequestContext, id: string, count: number) {
  await expect
    .poll(async () => {
      const builds: { phase: string }[] = await (
        await request.get(`/api/v1/apps/${id}/builds`)
      ).json();
      return builds.filter((b) => b.phase === "succeeded").length;
    })
    .toBe(count);
  await allRunning(request);
}

/** Waits until the demo's metrics (e2e/demo_app.py) cover every running app:
 * the overview's sparklines and fleet totals. */
async function metricsFed(request: APIRequestContext) {
  await expect
    .poll(async () => {
      const overview: { apps: { state: string; cpu: number | null; restarts: number | null }[] } =
        await (await request.get("/api/v1/admin/overview")).json();
      return overview.apps.every(
        (a) => a.state !== "running" || (a.cpu !== null && a.restarts !== null),
      );
    })
    .toBe(true);
}

/** Waits for the app page to show `running` and the data its tabs load. */
async function openApp(page: Page, id: string, tab?: string) {
  await page.goto(`/apps/${id}`);
  await expect(stateChip(page)).toHaveText("running");
  if (tab) await openTab(page, tab);
  await page.waitForLoadState("networkidle");
}

test("documentation screenshots", async ({ page, playwright }) => {
  // the API directly (the browser's console address only resolves in the browser)
  const request = await playwright.request.newContext({ baseURL: CONSOLE_URL });
  // a small, realistic fleet
  const sales = await createAppViaApi(request, {
    slug: "sales-dashboard",
    repo_url: "https://github.com/acme/sales-dashboard",
    main_file: "dashboard.py",
    tags: ["finance", "weekly"],
    secrets_toml:
      '[database]\nhost = "warehouse.internal"\nuser = "reporting"\npassword = "s3cr3t"\n',
  });
  await createAppViaApi(request, {
    slug: "handbook",
    repo_url: "https://github.com/acme/handbook",
    app_type: "static",
    build_command: "npm run build",
    output_dir: "dist",
    tags: ["docs"],
  });
  const churn = await createAppViaApi(request, {
    slug: "churn-model",
    repo_url: "https://github.com/acme/churn-model",
    public: false,
    allowed_groups: ["data-science", "customer-success"],
    tags: ["ml"],
  });
  await createAppViaApi(request, {
    slug: "support-assistant",
    repo_url: "https://github.com/acme/support-assistant",
    app_type: "python",
    start_command:
      "env GRADIO_SERVER_NAME=0.0.0.0 GRADIO_SERVER_PORT=$PORT python app.py",
    tags: ["ml", "support"],
  });
  const pipeline = await createAppViaApi(request, {
    slug: "pipeline-health",
    repo_url: "https://github.com/acme/pipeline-health",
    tags: ["ops"],
  });
  const forecast = await createAppViaApi(request, {
    slug: "demand-forecast",
    repo_url: "https://github.com/acme/demand-forecast",
    main_file: "forecast.py",
    tags: ["ml", "supply-chain"],
  });
  await allRunning(request);
  // sales-dashboard's history: a push (its webhook), then a manual redeploy
  const salesApp: { webhook_path: string } = await (
    await request.get(`/api/v1/apps/${sales.id}`)
  ).json();
  const pushed = await request.post(salesApp.webhook_path, {
    headers: { "X-GitHub-Event": "push" },
    data: { ref: "refs/heads/main" },
  });
  expect(pushed.status(), await pushed.text()).toBe(202);
  await succeededBuilds(request, sales.id, 2);
  const manual = await request.post(`/api/v1/apps/${sales.id}/deploy`);
  expect(manual.status(), await manual.text()).toBe(202);
  await succeededBuilds(request, sales.id, 3);
  // what needs attention: a dependency upgrade that doesn't resolve (the
  // previous build still serves), and a build in progress
  const patch = async (id: string, data: Record<string, unknown>) => {
    const res = await request.patch(`/api/v1/apps/${id}`, { data });
    expect(res.status(), await res.text()).toBe(200);
  };
  await patch(pipeline.id, { branch: FAILING_BRANCH });
  await reach(request, pipeline.id, "build_failed");
  await patch(forecast.id, { branch: SLOW_BRANCH });
  await reach(request, forecast.id, "building");
  await allRunning(request);
  await metricsFed(request);

  // -- the apps page ---------------------------------------------------------------
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "sales-dashboard" }),
  ).toBeVisible();
  await expect(page.getByRole("heading", { name: /^Needs attention/ })).toBeVisible();
  await page.waitForLoadState("networkidle");
  await shot(page, "console-apps");
  await page.getByRole("button", { name: "table", exact: true }).click();
  await page.mouse.move(0, 0); // no tooltip in the picture
  await page.waitForLoadState("networkidle");
  await shot(page, "apps-dashboard-mixed-types");
  await page.getByRole("button", { name: "cards", exact: true }).click();

  // -- the command palette (⌘K) ------------------------------------------------------
  await page.keyboard.press("ControlOrMeta+k");
  await page.keyboard.type("ml");
  await expect(page.getByRole("listbox", { name: "Results" })).toContainText("churn-model");
  await shot(page, "console-command-palette");
  await page.keyboard.press("Escape");

  // -- USER.md §1: deploying ---------------------------------------------------------
  // a taller window: the whole dialog, without scrolling inside it
  await page.setViewportSize({ width: 1280, height: 1100 });
  await page.getByRole("button", { name: "New app", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Deploy a new app" });
  // repository first (issue #406): the check fills in the name, type and main file
  const repoUrl = dialog.getByLabel("Git repository URL");
  const repoCheck = dialog.locator("#new-app-repo-check");
  await repoUrl.fill("https://github.com/acme/forecast");
  await repoUrl.blur(); // no field highlighted in the picture
  await expect(repoCheck).toContainText("found app.py");
  await shot(dialog, "user-new-app-dialog");
  // a private repository: a new token for this app (the field shows no secret)
  const accessRow = dialog.getByRole("button", { name: /^Repository access/ });
  await accessRow.click();
  await dialog.getByRole("combobox", { name: "Repository access" }).click();
  await page.getByRole("option", { name: "New credential…" }).click();
  await dialog.getByLabel("Token").fill("github_pat_11ABCDEFG0example");
  await dialog.getByLabel("Token").blur();
  await shot(dialog, "user-private-repo");
  await dialog.getByRole("combobox", { name: "Repository access" }).click();
  await page.getByRole("option", { name: "None — public repository" }).click();
  await accessRow.click(); // collapsed again
  // a static site: detected from the repository
  await repoUrl.fill("https://github.com/acme/handbook");
  await repoUrl.blur();
  await expect(
    dialog.getByRole("radio", { name: "Static site (detected)" }),
  ).toBeChecked();
  await dialog.getByLabel(/^Name/).fill("handbook-v2");
  await dialog.getByLabel("Build command (optional)").fill("npm run build");
  await dialog.getByLabel("Output directory").fill("dist");
  await dialog.getByLabel("Output directory").blur();
  await shot(page, "static-app-create-dialog");
  // a Python web app (issue #361): a framework template fills in the command
  await repoUrl.fill("https://github.com/acme/pricing-api");
  await repoUrl.blur();
  await expect(
    dialog.getByRole("radio", { name: "Python web app (detected)" }),
  ).toBeChecked();
  await dialog.getByLabel(/^Name/).fill("pricing-api");
  await dialog.getByRole("combobox", { name: "Framework" }).click();
  await page.getByRole("option", { name: "FastAPI" }).click();
  await dialog.getByRole("combobox", { name: "Framework" }).blur();
  await shot(page, "python-app-create-dialog");
  await page.keyboard.press("Escape");
  await page.setViewportSize({ width: 1280, height: 800 });

  await openApp(page, sales.id);
  await shot(page, "app-detail");

  await openApp(page, sales.id, "Builds");
  await page.locator("tr[data-build-id]").first().click();
  await expect(page.locator(".MuiCollapse-entered")).toBeVisible(); // fully expanded
  await expect(page.getByText("[build] pushed")).toBeInViewport();
  await shot(page, "user-app-builds", { fullPage: true });

  // a failed build: its log opens at the failed stage
  await page.goto(`/apps/${pipeline.id}`);
  await expect(stateChip(page)).toHaveText("build failed");
  await openTab(page, "Builds");
  await expect(page.getByRole("button", { name: /failed: Build/ })).toHaveAttribute(
    "aria-expanded",
    "true",
  );
  await page.waitForLoadState("networkidle");
  await shot(page, "user-app-build-failed", { fullPage: true });

  // -- §2 settings, §3 secrets, §4 sharing ---------------------------------------------
  await openApp(page, sales.id, "Settings");
  await shot(page, "user-app-settings", { fullPage: true });
  await openApp(page, sales.id, "Secrets");
  await shot(page, "user-app-secrets");
  await openApp(page, churn.id, "Sharing");
  await shot(page, "console-sharing");

  // -- §6 observing --------------------------------------------------------------------
  await openApp(page, sales.id, "Metrics");
  await expect(
    page
      .locator("svg")
      .filter({ has: page.locator("path") })
      .first(),
  ).toBeVisible();
  await shot(page, "console-metrics");
  await openApp(page, sales.id, "Logs");
  await expect(
    page.getByText("You can now view your Streamlit app"),
  ).toBeVisible();
  await shot(page, "user-app-logs");

  // -- USER.md §1: private repositories (git credentials) ------------------------------
  // the demo's git hosts answer every access test (e2e/demo_app.py)
  const credential = async (data: Record<string, unknown>) => {
    const res = await request.post("/api/v1/git-credentials", { data });
    expect(res.status(), await res.text()).toBe(201);
    return (await res.json()) as { id: string };
  };
  const team = await credential({
    name: "acme-github",
    kind: "https_token",
    host: "github.com",
    token: "github_pat_11ABCDEFG0demo0token",
    scope: "group",
    owner_groups: ["data-science"],
  });
  const attached = await request.patch(`/api/v1/apps/${sales.id}`, {
    data: { git_credential_id: team.id },
  });
  expect(attached.status(), await attached.text()).toBe(200);
  await credential({
    name: "gitlab-internal",
    kind: "https_token",
    host: "gitlab.internal.example.com",
    username: "oauth2",
    token: "glpat-demo0token0value",
    scope: "platform",
  });
  await credential({
    name: "forecast-deploy-key",
    kind: "ssh_key",
    host: "github.com",
    private_key: generateKeyPairSync("ed25519")
      .privateKey.export({ type: "pkcs8", format: "pem" })
      .toString(),
    known_hosts:
      "github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl",
  });
  await page.goto("/credentials");
  await expect(
    page.getByRole("row").filter({ hasText: "acme-github" }),
  ).toContainText("sales-dashboard");
  await page.waitForLoadState("networkidle");
  await shot(page, "user-git-credentials");
  await page.getByRole("button", { name: "New credential" }).click();
  const newCredential = page.getByRole("dialog", {
    name: "New git credential",
  });
  await newCredential
    .getByRole("textbox", { name: "Name", exact: true })
    .fill("ml-models");
  await newCredential
    .getByRole("textbox", { name: "Host", exact: true })
    .fill("github.com");
  await newCredential.getByLabel("Token").fill("github_pat_11ABCDEFG0example");
  await newCredential.getByLabel("The apps of groups").check();
  await newCredential.getByLabel("Token").blur();
  await shot(newCredential, "user-new-git-credential");
  await page.keyboard.press("Escape");

  // -- USER.md §2: rolling back (issue #355) ------------------------------------------
  // a release that went wrong: back to the one before
  const redeployed = await request.post(`/api/v1/apps/${sales.id}/deploy`);
  expect(redeployed.status(), await redeployed.text()).toBe(202);
  await succeededBuilds(request, sales.id, 4);
  await openApp(page, sales.id, "Builds");
  const previousId = await page.locator("tr[data-build-id]").nth(1).getAttribute("data-build-id");
  const previous = page.locator(`tr[data-build-id="${previousId}"]`);
  await previous.getByRole("button", { name: "Roll back to this" }).click();
  await expect(page.getByRole("dialog")).toContainText("pinned to that commit");
  await shot(page, "user-app-rollback");
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Roll back" })
    .click();
  await expect(previous).toContainText("Serving");
  await allRunning(request);
  await openApp(page, sales.id);
  await expect(page.getByTestId("older-build")).toBeVisible();
  await page.mouse.move(0, 0); // no tooltip in the picture
  await shot(page, "user-app-pinned");

  // -- USER.md §2: moving to another repository (issue #384) ---------------------------
  await openApp(page, sales.id, "Settings");
  const source = settingsSection(page, "Source");
  const repository = source.getByRole("textbox", { name: "Repository" });
  await repository.fill("https://gitlab.internal.example.com/finance/sales-dashboard");
  await repository.blur();
  await expect(
    source.getByText(/earlier builds can no longer be redeployed/),
  ).toBeVisible();
  // the section, and the unsaved-changes bar below it
  await source.evaluate((el) => window.scrollTo(0, el.getBoundingClientRect().top + window.scrollY - 120));
  await expect(unsavedBar(page)).toBeVisible();
  await shot(page, "user-app-move-repository");
  await request.dispose();
});
