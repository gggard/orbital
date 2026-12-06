import { expect, test } from "@playwright/test";
import { card, createAppViaApi, expectRunning, openTab, stateChip, uniqueSlug } from "./helpers";

test.describe("New app dialog", () => {
  test("deploys a Streamlit app", async ({ page }) => {
    const slug = uniqueSlug("st");
    await page.goto("/");
    await page.getByRole("button", { name: "New app", exact: true }).click();

    const dialog = page.getByRole("dialog", { name: "Deploy a new app" });
    await dialog.getByLabel(/^Name/).fill(slug);
    await dialog.getByLabel("Git repository URL").fill("https://github.com/acme/dashboard");
    await expect(dialog.getByRole("radio", { name: /^Streamlit/ })).toBeChecked();
    await dialog.getByLabel("Main file").fill("app.py");
    await dialog.getByRole("button", { name: "Deploy" }).click();

    // the dialog takes us to the new app's page, which follows it to running
    await expect(dialog).toBeHidden();
    await expect(page).toHaveURL(/\/apps\/[0-9a-f]+$/);
    await expect(page.getByRole("heading", { name: slug })).toBeVisible();
    await expect(stateChip(page)).toBeVisible();
    await expectRunning(page);

    await openTab(page, "Builds");
    await expect(page.getByRole("row").filter({ hasText: "succeeded" })).toHaveCount(1);

    // and it's listed on the apps page
    await page.goto("/");
    await expect(page.getByRole("heading", { name: slug })).toBeVisible();
  });

  test("deploys a static site", async ({ page }) => {
    const slug = uniqueSlug("site");
    await page.goto("/");
    await page.getByRole("button", { name: "New app", exact: true }).click();

    const dialog = page.getByRole("dialog", { name: "Deploy a new app" });
    await dialog.getByLabel(/^Name/).fill(slug);
    await dialog.getByLabel("Git repository URL").fill("https://github.com/acme/site");
    await dialog.getByRole("radio", { name: /^Static site/ }).check();
    // static sites have no Python or secrets, but a build command and output dir
    await expect(dialog.getByLabel("Main file")).toBeHidden();
    await expect(dialog.getByRole("button", { name: /^Secrets/ })).toBeHidden();
    await dialog.getByLabel("Build command (optional)").fill("npm run build");
    await dialog.getByLabel("Output directory").fill("dist");
    await dialog.getByRole("button", { name: "Deploy" }).click();

    await expect(dialog).toBeHidden();
    await expect(page.getByRole("heading", { name: slug })).toBeVisible();
    await expectRunning(page);
    // no Secrets tab for a static site
    await expect(page.getByRole("tab", { name: "Settings" })).toBeVisible();
    await expect(page.getByRole("tab", { name: "Secrets" })).toHaveCount(0);

    await openTab(page, "Settings");
    await expect(card(page, "Source").getByLabel("Build command (optional)")).toHaveValue(
      "npm run build",
    );
    await expect(card(page, "Source").getByLabel("Output directory")).toHaveValue("dist");
  });

  test("deploys a Python web app from a framework template", async ({ page }) => {
    const slug = uniqueSlug("pyweb");
    await page.goto("/");
    await page.getByRole("button", { name: "New app", exact: true }).click();

    const dialog = page.getByRole("dialog", { name: "Deploy a new app" });
    await dialog.getByLabel(/^Name/).fill(slug);
    await dialog.getByLabel("Git repository URL").fill("https://github.com/acme/api");
    await dialog.getByRole("radio", { name: /^Python web app/ }).check();
    await expect(dialog.getByLabel("Main file")).toBeHidden();
    await dialog.getByRole("combobox", { name: "Framework" }).click();
    await page.getByRole("option", { name: "FastAPI" }).click();
    await expect(dialog.getByRole("textbox", { name: "Start command" })).toHaveValue(
      "uvicorn main:app --host 0.0.0.0 --port $PORT",
    );
    await expect(dialog.getByLabel("Health check path")).toHaveValue("/docs");
    await dialog.getByRole("button", { name: "Deploy" }).click();

    await expect(dialog).toBeHidden();
    await expect(page.getByRole("heading", { name: slug })).toBeVisible();
    await expectRunning(page);
    await expect(page.getByText("uvicorn main:app --host 0.0.0.0 --port $PORT")).toBeVisible();
    // secrets apply: they reach the app as a TOML file
    await openTab(page, "Secrets");
    await expect(page.getByText("ORBITAL_SECRETS_FILE")).toBeVisible();

    // a new health path restarts the app; it survives a reload
    await openTab(page, "Settings");
    const source = card(page, "Source");
    await source.getByLabel("Health check path").fill("/healthz");
    await expect(source.getByText("saving restarts the app")).toBeVisible();
    await source.getByRole("button", { name: "Save" }).click();
    await expect(page.getByText("settings saved — restart scheduled")).toBeVisible();
    await page.reload();
    await openTab(page, "Settings");
    await expect(card(page, "Source").getByLabel("Health check path")).toHaveValue("/healthz");
  });
});

test.describe("rollback", () => {
  test("redeploys an earlier build from the Builds tab and pins the app", async ({ page, request }) => {
    const app = await createAppViaApi(request, {
      slug: uniqueSlug("rb"),
      repo_url: "https://github.com/acme/rollback",
    });
    await page.goto(`/apps/${app.id}`);
    await expectRunning(page);
    // a second release
    await page.getByRole("button", { name: "Redeploy", exact: true }).click();
    await openTab(page, "Builds");
    const rows = page.getByRole("row").filter({ hasText: "succeeded" });
    await expect(rows).toHaveCount(2, { timeout: 30_000 });
    await expectRunning(page);
    // newest first: the current build has no redeploy button, the first one has
    await expect(rows.first()).toContainText("current");
    await expect(rows.first().getByRole("button", { name: "Redeploy this build" })).toHaveCount(0);
    const first = rows.last();
    const firstId = (await first.getByRole("cell").first().innerText()).trim();

    await first.getByRole("button", { name: "Redeploy this build" }).click();
    const dialog = page.getByRole("dialog", { name: `Redeploy build ${firstId}?` });
    await expect(dialog).toContainText("pinned to that commit");
    await dialog.getByRole("button", { name: "Redeploy" }).click();
    await expect(page.getByText(`rolling back to build ${firstId}`)).toBeVisible();

    // back on the first build, without a new one, and pinned
    await expect(rows.last()).toContainText("current", { timeout: 30_000 });
    await expect(rows).toHaveCount(2);
    await expectRunning(page);
    await expect(page.getByRole("alert").filter({ hasText: "Pinned to commit" })).toContainText(
      `(build ${firstId})`,
    );
    await openTab(page, "Overview");
    await expect(page.getByTestId("older-build")).toBeVisible();

    // a redeploy unpins: a third build, of the branch head
    await page.getByRole("button", { name: "Redeploy", exact: true }).click();
    await expect(page.getByText(/Pinned to commit/)).toBeHidden({ timeout: 30_000 });
    await openTab(page, "Builds");
    await expect(rows).toHaveCount(3, { timeout: 30_000 });
    await expect(rows.first()).toContainText("current");
  });
});

test.describe("private repositories", () => {
  test("a new credential that can't read the repository creates nothing", async ({ page, request }) => {
    // .invalid never resolves: the access test fails, whatever the network
    const slug = uniqueSlug("priv");
    await page.goto("/");
    await page.getByRole("button", { name: "New app", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Deploy a new app" });
    await dialog.getByLabel(/^Name/).fill(slug);
    await dialog.getByLabel("Git repository URL").fill("https://git.invalid/acme/private");
    await dialog.getByRole("button", { name: /^Repository access/ }).click();
    await dialog.getByRole("combobox", { name: "Repository access" }).click();
    await page.getByRole("option", { name: "New credential…" }).click();
    await expect(dialog.getByLabel("Credential name")).toHaveValue(slug);
    await dialog.getByLabel("Token").fill("ghp_e2e_not_a_real_token");
    await dialog.getByRole("button", { name: "Deploy" }).click();

    await expect(dialog.getByRole("alert")).toContainText(
      `repository access test with git credential '${slug}' failed`,
      { timeout: 45_000 },
    );
    await expect(dialog.getByRole("alert")).not.toContainText("ghp_e2e_not_a_real_token");
    // neither the app nor the credential exists
    const apps: { slug: string }[] = await (await request.get("/api/v1/apps")).json();
    expect(apps.map((a) => a.slug)).not.toContain(slug);
    const credentials: { name: string }[] = await (await request.get("/api/v1/git-credentials")).json();
    expect(credentials.map((c) => c.name)).not.toContain(slug);
  });
});

test.describe("persistent storage", () => {
  test("added with the app, grown, and named by the delete dialog", async ({ page }) => {
    const slug = uniqueSlug("vol");
    await page.goto("/");
    await page.getByRole("button", { name: "New app", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Deploy a new app" });
    await dialog.getByLabel(/^Name/).fill(slug);
    await dialog.getByLabel("Git repository URL").fill("https://github.com/acme/notes");
    await dialog.getByRole("button", { name: /^Branch, tags & storage/ }).click();
    await dialog.getByLabel("Persistent storage (optional)").fill("1Gi");
    await dialog.getByRole("button", { name: "Deploy" }).click();
    await expect(dialog).toBeHidden();
    await expectRunning(page);

    await openTab(page, "Settings");
    const storage = card(page, "Persistent storage");
    await expect(storage.getByLabel("Size")).toHaveValue("1Gi");
    await storage.getByLabel("Size").fill("512Mi");
    await expect(storage.getByText("can only grow (the volume has 1Gi)")).toBeVisible();
    await storage.getByLabel("Size").fill("2Gi");
    await storage.getByRole("button", { name: "Grow" }).click();
    await expect(page.getByText("volume grown — the app restarts on it")).toBeVisible();
    await expectRunning(page);

    await page.getByRole("button", { name: "Delete this app" }).click();
    await expect(page.getByRole("dialog")).toContainText(
      "This also deletes its 2Gi volume and all the data on it.",
    );
  });
});

test.describe("app settings", () => {
  test("moves to another repository: a rebuild, and earlier builds aren't redeployable", async ({
    page,
    request,
  }) => {
    const app = await createAppViaApi(request, {
      slug: uniqueSlug("mv"),
      repo_url: "https://github.com/streamlit/streamlit-example",
    });
    await page.goto(`/apps/${app.id}`);
    await expectRunning(page);

    await openTab(page, "Settings");
    const source = card(page, "Source");
    await source.getByLabel("Repository").fill("https://github.com/streamlit/streamlit-hello");
    await source.getByLabel("Main file").fill("Hello.py");
    await expect(source.getByText(/earlier builds can no longer be redeployed/)).toBeVisible();
    await expect(card(page, "Repository access")).toContainText("https://github.com/streamlit/streamlit-hello");
    await source.getByRole("button", { name: "Save" }).click();
    await expect(page.getByText("settings saved — rebuild scheduled")).toBeVisible();

    await expect
      .poll(async () => (await (await request.get(`/api/v1/apps/${app.id}/builds`)).json()).length)
      .toBe(2);
    await page.reload();
    await expectRunning(page);
    await openTab(page, "Builds");
    const old = page.getByRole("row").filter({ hasText: "other repository" });
    await expect(old).toHaveCount(1);
    await expect(old.getByRole("button", { name: "Redeploy this build" })).toHaveCount(0);
  });

  test("settings persist across a reload", async ({ page, request }) => {
    const app = await createAppViaApi(request, {
      slug: uniqueSlug("cfg"),
      repo_url: "https://github.com/acme/cfg",
    });
    await page.goto(`/apps/${app.id}`);
    await expectRunning(page);

    await openTab(page, "Settings");
    const source = card(page, "Source");
    await source.getByLabel("Branch").fill("develop");
    await source.getByLabel("Main file").fill("src/app.py");
    await source.getByRole("button", { name: "Save" }).click();
    await expect(page.getByText("settings saved — rebuild scheduled")).toBeVisible();

    const hibernation = card(page, "Hibernation");
    await hibernation.getByLabel("Idle timeout (hours)").fill("2");
    await hibernation.getByRole("button", { name: "Save" }).click();
    await expect(page.getByText("hibernation settings saved")).toBeVisible();

    // a source change rebuilds the app: a second build, then running again
    await expect
      .poll(async () => (await (await request.get(`/api/v1/apps/${app.id}/builds`)).json()).length)
      .toBe(2);

    await page.reload();
    await expectRunning(page);
    await expect(page.getByText("sleeps after 2.0h idle")).toBeVisible();
    await openTab(page, "Settings");
    await expect(card(page, "Source").getByLabel("Branch")).toHaveValue("develop");
    await expect(card(page, "Source").getByLabel("Main file")).toHaveValue("src/app.py");
    await expect(card(page, "Hibernation").getByLabel("Idle timeout (hours)")).toHaveValue("2");
    await expect(card(page, "Source").getByRole("button", { name: "Save" })).toBeDisabled();
  });

  test("secrets persist across a reload", async ({ page, request }) => {
    const app = await createAppViaApi(request, {
      slug: uniqueSlug("sec"),
      repo_url: "https://github.com/acme/sec",
    });
    const secrets = 'api_key = "s3cret"\n\n[db]\nhost = "db.internal"\n';
    await page.goto(`/apps/${app.id}`);
    await expectRunning(page);

    await openTab(page, "Secrets");
    const editor = page.getByRole("textbox");
    await expect(editor).toHaveValue("");
    await editor.fill(secrets);
    await page.getByRole("button", { name: "Save & restart app" }).click();
    await expect(page.getByText("secrets saved — app restarting")).toBeVisible();
    await expect(page.getByRole("button", { name: "Save & restart app" })).toBeDisabled();

    await page.reload();
    await openTab(page, "Secrets");
    await expect(page.getByRole("textbox")).toHaveValue(secrets);
  });

  test("clones an app with its secrets, then into another type", async ({ page, request }) => {
    // issue #385
    const app = await createAppViaApi(request, {
      slug: uniqueSlug("orig"),
      repo_url: "https://github.com/acme/orig",
      branch: "dev",
      tags: ["cloned"],
      secrets_toml: 'api_key = "s3cret"\n',
    });
    await page.goto(`/apps/${app.id}`);
    await page.getByRole("button", { name: "Clone", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: `Clone ${app.slug}` });
    await expect(dialog.getByLabel("Git repository URL")).toHaveValue("https://github.com/acme/orig");
    await dialog.getByRole("button", { name: /^Branch, tags & storage/ }).click();
    await expect(dialog.getByRole("textbox", { name: "Branch" })).toHaveValue("dev");
    await expect(dialog.getByLabel(`Copy the secrets of ${app.slug}`)).toBeChecked();
    const copy = uniqueSlug("copy");
    await dialog.getByLabel(/^Name/).fill(copy);
    await dialog.getByRole("button", { name: `Clone as ${copy}` }).click();

    await expect(dialog).toBeHidden();
    await expect(page.getByRole("heading", { name: copy })).toBeVisible();
    await expectRunning(page);
    await openTab(page, "Secrets");
    await expect(page.getByRole("textbox")).toHaveValue('api_key = "s3cret"\n');

    // a static clone: the type is selectable, the secrets stay behind
    await page.goto(`/apps/${app.id}`);
    await page.getByRole("button", { name: "Clone", exact: true }).click();
    const site = uniqueSlug("site");
    await dialog.getByLabel(/^Name/).fill(site);
    await dialog.getByRole("radio", { name: /^Static site/ }).check();
    await expect(dialog.getByText(/A static site has no secrets/)).toBeVisible();
    await dialog.getByRole("button", { name: `Clone as ${site}` }).click();
    await expect(dialog).toBeHidden();
    await expect(page.getByRole("heading", { name: site })).toBeVisible();
    await expectRunning(page);
    await expect(page.getByRole("tab", { name: "Secrets" })).toHaveCount(0);
  });
});

test.describe("apps table", () => {
  test("every column fits at a laptop width", async ({ page, request }) => {
    // next to the activity rail, at 1280px the last columns only showed after
    // scrolling the table sideways (and screenshots, without scrollbars, cut them)
    await createAppViaApi(request, {
      slug: uniqueSlug("tbl"),
      repo_url: "https://github.com/acme/wide",
      main_file: "app.py",
      tags: ["finance", "weekly"],
    });
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto("/");
    await page.getByRole("button", { name: "table", exact: true }).click();
    const table = page.getByRole("table");
    await expect(table).toBeVisible();

    const container = table.locator("xpath=..");
    const widths = await container.evaluate((el) => [el.scrollWidth, el.clientWidth]);
    expect(widths[0], "the table needs a sideways scroll").toBeLessThanOrEqual(widths[1]);
    await expect(page.getByRole("columnheader", { name: "Updated" })).toBeInViewport({ ratio: 1 });
  });
});
