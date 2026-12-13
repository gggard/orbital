import { expect, test } from "@playwright/test";
import {
  appAction,
  createAppViaApi,
  expectRunning,
  openTab,
  settingsSection,
  stateChip,
  uniqueSlug,
  unsavedBar,
} from "./helpers";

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
    await expect(page.getByRole("row").filter({ hasText: "Serving" })).toHaveCount(1);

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
    await expect(settingsSection(page, "Source").getByLabel("Build command (optional)")).toHaveValue(
      "npm run build",
    );
    await expect(settingsSection(page, "Source").getByLabel("Output directory")).toHaveValue("dist");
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
    const source = settingsSection(page, "Source");
    await source.getByLabel("Health check path").fill("/healthz");
    await expect(unsavedBar(page)).toContainText("saving restarts the app");
    await unsavedBar(page).getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByText("settings saved — restart scheduled")).toBeVisible();
    await page.reload();
    await openTab(page, "Settings");
    await expect(settingsSection(page, "Source").getByLabel("Health check path")).toHaveValue("/healthz");
  });
});

test.describe("rollback", () => {
  test("rolls back to an earlier build from the Builds tab and pins the app", async ({ page, request }) => {
    const app = await createAppViaApi(request, {
      slug: uniqueSlug("rb"),
      repo_url: "https://github.com/acme/rollback",
    });
    await page.goto(`/apps/${app.id}`);
    await expectRunning(page);
    // a second release
    await page.getByRole("button", { name: "Redeploy", exact: true }).click();
    await openTab(page, "Builds");
    const rows = page.locator("tr[data-build-id]");
    await expect(rows).toHaveCount(2, { timeout: 30_000 });
    await expectRunning(page);
    // newest first: the serving build has no rollback button, the first one has
    await expect(rows.first()).toContainText("Serving", { timeout: 30_000 });
    await expect(rows.first()).toContainText("Simulated commit");
    await expect(rows.first().getByRole("button", { name: "Roll back to this" })).toHaveCount(0);
    const first = rows.last();
    await expect(first).toContainText("succeeded");
    await expect(first).toContainText("created"); // what triggered it
    const firstId = (await first.getAttribute("data-build-id"))!;

    await first.getByRole("button", { name: "Roll back to this" }).click();
    const dialog = page.getByRole("dialog", { name: "Roll back to 0000000?" });
    await expect(dialog).toContainText(`build ${firstId}`);
    await expect(dialog).toContainText("pinned to that commit");
    await dialog.getByRole("button", { name: "Roll back" }).click();
    await expect(page.getByText(`rolling back to build ${firstId}`)).toBeVisible();

    // back on the first build, without a new one, and pinned
    const rolledBack = page.locator(`tr[data-build-id="${firstId}"]`);
    await expect(rolledBack).toContainText("Serving", { timeout: 30_000 });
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
    await expect(rows.first()).toContainText("Serving", { timeout: 30_000 });
  });
});

test.describe("build log", () => {
  // The local platform has no cluster to read build pods' logs from (its log
  // endpoint answers a short simulated one, e2e/local_app.py), so these tests
  // serve a real-looking one, in the format k8s/inspect.py writes.
  const fetchDetect = [
    "--- fetch ---",
    "[fetch] cloning https://github.com/acme/forecast.git (branch main)",
    "[fetch] at commit 9c41e07d2b1f0a6c3e5d7f9b1a2c4e6f8a0b2c4d",
    "--- detect ---",
    "[detect] using ./requirements.txt",
    "[detect] generated Dockerfile:",
    "FROM registry.local/orbital-streamlit:3.12",
  ];
  const SUCCEEDED_LOG = [
    ...fetchDetect,
    "--- buildkit ---",
    "[build] building and pushing registry.local/app-a1:b1",
    "#7 [4/5] RUN uv pip install --system -r /tmp/deps/requirements.txt",
    "#7 3.032 Installed 6 packages in 118ms",
    "#8 [5/5] COPY --chown=1000:1000 . /app",
    "[build] pushed registry.local/app-a1:b1 (sha256:0123abcd)",
  ].join("\n");
  const FAILED_LOG = [
    ...fetchDetect,
    "--- buildkit ---",
    "#7 [4/5] RUN uv pip install --system -r /tmp/deps/requirements.txt",
    "#7 0.198 Resolved 41 packages in 160ms",
    "#7 0.231   × No solution found when resolving dependencies:",
    "#7 0.231   ╰─▶ Because there is no version of prophet==2.0 and you require prophet==2.0,",
    "#7 0.231       we can conclude that your requirements are unsatisfiable.",
    '#7 ERROR: process "/bin/sh -c uv pip install" did not complete successfully: exit code: 1',
  ].join("\n");

  test("a succeeded build's log, on a click, with copy and download", async ({ page, request }) => {
    const app = await createAppViaApi(request, {
      slug: uniqueSlug("log"),
      repo_url: "https://github.com/acme/log",
    });
    await page.route("**/api/v1/apps/*/builds/*/logs", (route) =>
      route.fulfill({ status: 200, contentType: "text/plain", body: SUCCEEDED_LOG }),
    );
    await page.goto(`/apps/${app.id}`);
    await expectRunning(page);
    await openTab(page, "Builds");
    const row = page.locator("tr[data-build-id]").first();
    // nothing opens by itself for a succeeded build
    await expect(page.getByTestId("build-log")).toHaveCount(0);
    await row.getByRole("button", { name: /^Log of build/ }).click();
    await expect(row.getByRole("button", { name: /^Log of build/ })).toHaveAttribute("aria-expanded", "true");
    await expect(page.getByRole("heading", { name: /Build 0000000 log/ })).toBeVisible();
    await expect(page.getByTestId("build-log")).toBeVisible();
    // the build's result opens; the other stages are collapsed, with a summary
    await expect(page.getByRole("button", { name: /done: Build/ })).toHaveAttribute("aria-expanded", "true");
    await expect(page.getByText("[build] pushed registry.local/app-a1:b1")).toBeVisible();
    const fetch = page.getByRole("button", { name: /done: Fetch/ });
    await expect(fetch).toHaveAttribute("aria-expanded", "false");
    await expect(fetch).toContainText("cloned acme/forecast @ 9c41e07");
    await fetch.click();
    await expect(page.getByText("[fetch] cloning https://github.com/acme/forecast.git (branch main)")).toBeVisible();
    await expect(page.getByTestId("stage-deploy")).toContainText("serving now");

    const download = page.waitForEvent("download");
    await page.getByRole("button", { name: "Download" }).click();
    expect((await download).suggestedFilename()).toMatch(/-build-.+\.log$/);

    // the keyboard closes it again
    await row.getByRole("button", { name: /^Log of build/ }).focus();
    await page.keyboard.press("Enter");
    await expect(page.getByTestId("build-log")).toBeHidden();
  });

  test("a failed build opens its log, keeps the previous build serving, and retries", async ({ page, request }) => {
    const app = await createAppViaApi(request, {
      slug: uniqueSlug("fail"),
      repo_url: "https://github.com/acme/fail",
    });
    await page.route("**/api/v1/apps/*/builds/*/logs", (route) =>
      route.fulfill({ status: 200, contentType: "text/plain", body: FAILED_LOG }),
    );
    await page.goto(`/apps/${app.id}`);
    await expectRunning(page);
    // the simulated platform fails the builds of a branch named "broken"
    const res = await request.patch(`/api/v1/apps/${app.id}`, { data: { branch: "broken" } });
    expect(res.status(), await res.text()).toBeLessThan(300);
    await expect(page.getByTestId("app-state")).toHaveText("build failed", { timeout: 30_000 });

    await openTab(page, "Builds");
    const rows = page.locator("tr[data-build-id]");
    await expect(rows).toHaveCount(2);
    await expect(rows.first()).toContainText("failed");
    await expect(rows.first()).toContainText("repository change"); // a new branch
    await expect(rows.last()).toContainText("Serving");
    // the failed build's log opens by itself; its deploy was skipped
    await expect(rows.first().getByRole("button", { name: /^Log of build/ })).toHaveAttribute("aria-expanded", "true");
    const build = page.getByRole("button", { name: /failed: Build/ });
    await expect(build).toHaveAttribute("aria-expanded", "true");
    await expect(build).toContainText("step 4/5 · RUN uv pip install --system -r /tmp/deps/requirements.txt exited with 1");
    const errors = page.getByTestId("build-log").locator("[data-error]"); // one highlighted block
    await expect(errors).toHaveCount(1);
    await expect(errors).toContainText("× No solution found when resolving dependencies:");
    await expect(errors).toContainText("exit code: 1");
    await expect(errors).not.toContainText("Resolved 41 packages");
    await expect(errors).toBeInViewport();
    await expect(page.getByTestId("stage-deploy")).toContainText(
      "skipped · the previous build keeps serving",
    );

    // Retry: a new build of the branch, which fails again here
    await rows.first().getByRole("button", { name: "Retry" }).click();
    await expect(page.getByText("retry scheduled")).toBeVisible();
    await expect(rows).toHaveCount(3, { timeout: 30_000 });
    await expect(rows.first()).toContainText("failed", { timeout: 30_000 });
    await expect(rows.first().getByRole("button", { name: "Retry" })).toBeVisible();
    await expect(rows.nth(1).getByRole("button", { name: "Retry" })).toHaveCount(0);
    await expect(rows.last()).toContainText("Serving");
  });

  test("rolls back from the Overview's recent deploys", async ({ page, request }) => {
    const app = await createAppViaApi(request, {
      slug: uniqueSlug("rbo"),
      repo_url: "https://github.com/acme/rollback-overview",
    });
    await page.goto(`/apps/${app.id}`);
    await expectRunning(page);
    await page.getByRole("button", { name: "Redeploy", exact: true }).click();
    const deploys = page.getByTestId("recent-deploy");
    await expect(deploys).toHaveCount(2, { timeout: 30_000 });
    await expectRunning(page);
    await expect(deploys.first()).toContainText("serving", { timeout: 30_000 });
    await expect(deploys.first()).toContainText("manual deploy");
    await expect(deploys.last()).toContainText("created");

    const builds: { id: string }[] = await (await request.get(`/api/v1/apps/${app.id}/builds`)).json();
    const firstId = builds[0].id;
    await deploys.last().getByRole("button", { name: `Roll back to build ${firstId}` }).click();
    const dialog = page.getByRole("dialog", { name: `Roll back to build ${firstId}?` });
    await expect(dialog).toContainText("pinned to that commit");
    await dialog.getByRole("button", { name: "Roll back" }).click();
    await expect(page.getByText(`rolling back to build ${firstId}`)).toBeVisible();

    await expect(deploys.last()).toContainText("serving", { timeout: 30_000 });
    await expect(deploys).toHaveCount(2);
    await expectRunning(page);
    await expect(page.getByTestId("pinned")).toBeVisible();
    await expect(page.getByTestId("older-build")).toBeVisible();

    // All builds opens the Builds tab, at its own URL, which survives a reload
    await page.getByRole("link", { name: "All builds →" }).click();
    await expect(page).toHaveURL(new RegExp(`/apps/${app.id}\\?tab=builds$`));
    await expect(page.getByRole("tab", { name: "Builds", exact: true })).toHaveAttribute("aria-selected", "true");
    await page.reload();
    await expect(page.getByRole("tab", { name: "Builds", exact: true })).toHaveAttribute("aria-selected", "true");
    await openTab(page, "Overview");
    await expect(page).toHaveURL(new RegExp(`/apps/${app.id}$`));
  });

  test("deploys a given commit from the overflow menu, which pins the app", async ({ page, request }) => {
    const app = await createAppViaApi(request, {
      slug: uniqueSlug("dc"),
      repo_url: "https://github.com/acme/deploy-commit",
    });
    await page.goto(`/apps/${app.id}`);
    await expectRunning(page);
    await appAction(page, "Deploy a commit…");
    const dialog = page.getByRole("dialog", { name: "Deploy a commit" });
    await dialog.getByLabel("Commit").fill("abc123");
    await expect(dialog.getByRole("button", { name: "Deploy" })).toBeDisabled();
    const sha = "0123456789abcdef0123456789abcdef01234567";
    await dialog.getByLabel("Commit").fill(sha);
    await dialog.getByRole("button", { name: "Deploy" }).click();
    await expect(page.getByText(`deploy of commit ${sha.slice(0, 12)} scheduled`)).toBeVisible();
    await expect(page.getByRole("alert").filter({ hasText: "Pinned to commit" })).toContainText(sha.slice(0, 10));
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
    const storage = settingsSection(page, "Runtime & storage");
    await expect(storage.getByLabel("Size")).toHaveValue("1Gi");
    await storage.getByLabel("Size").fill("512Mi");
    await expect(storage.getByText("can only grow (the volume has 1Gi)")).toBeVisible();
    await expect(unsavedBar(page).getByRole("button", { name: "Save", exact: true })).toBeDisabled();
    await storage.getByLabel("Size").fill("2Gi");
    await unsavedBar(page).getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByText("settings saved — restart scheduled")).toBeVisible();
    await expectRunning(page);

    await page.getByRole("button", { name: "Delete app" }).click();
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
    const source = settingsSection(page, "Source");
    await source.getByLabel("Repository", { exact: true }).fill("https://github.com/streamlit/streamlit-hello");
    await source.getByLabel("Main file").fill("Hello.py");
    await expect(source.getByText(/earlier builds can no longer be redeployed/)).toBeVisible();
    await expect(source).toContainText("credentials for github.com over HTTPS");
    await unsavedBar(page).getByRole("button", { name: "Save and rebuild" }).click();
    await expect(page.getByText("settings saved — rebuild scheduled")).toBeVisible();

    await expect
      .poll(async () => (await (await request.get(`/api/v1/apps/${app.id}/builds`)).json()).length)
      .toBe(2);
    await page.reload();
    await expectRunning(page);
    await openTab(page, "Builds");
    const old = page.getByRole("row").filter({ hasText: "other repository" });
    await expect(old).toHaveCount(1);
    await expect(old.getByRole("button", { name: "Roll back to this" })).toHaveCount(0);
  });

  test("settings persist across a reload", async ({ page, request }) => {
    const app = await createAppViaApi(request, {
      slug: uniqueSlug("cfg"),
      repo_url: "https://github.com/acme/cfg",
    });
    await page.goto(`/apps/${app.id}`);
    await expectRunning(page);

    await openTab(page, "Settings");
    // two sections, one save
    const source = settingsSection(page, "Source");
    await source.getByLabel("Branch").fill("develop");
    await source.getByLabel("Main file").fill("src/app.py");
    const runtime = settingsSection(page, "Runtime & storage");
    await runtime.getByLabel("Idle timeout (hours)").fill("2");
    const bar = unsavedBar(page);
    await expect(bar).toContainText(
      "3 unsaved changes · Source › Branch, Main file · Runtime & storage › Idle timeout — saving rebuilds the app",
    );
    await bar.getByRole("button", { name: "Save and rebuild" }).click();
    await expect(page.getByText("settings saved — rebuild scheduled")).toBeVisible();
    await expect(bar).toBeHidden();

    // a source change rebuilds the app: a second build, then running again
    await expect
      .poll(async () => (await (await request.get(`/api/v1/apps/${app.id}/builds`)).json()).length)
      .toBe(2);

    await page.reload();
    await expectRunning(page);
    // the reload stays on the Settings tab (it's in the URL)
    await expect(page.getByRole("tab", { name: "Settings" })).toHaveAttribute("aria-selected", "true");
    await openTab(page, "Overview");
    await expect(page.getByText("Sleeps after 2 h idle", { exact: false })).toBeVisible();
    await openTab(page, "Settings");
    await expect(settingsSection(page, "Source").getByLabel("Branch")).toHaveValue("develop");
    await expect(settingsSection(page, "Source").getByLabel("Main file")).toHaveValue("src/app.py");
    await expect(settingsSection(page, "Runtime & storage").getByLabel("Idle timeout (hours)")).toHaveValue("2");
    await expect(unsavedBar(page)).toBeHidden();
  });

  test("asks before leaving the settings with unsaved changes", async ({ page, request }) => {
    const app = await createAppViaApi(request, {
      slug: uniqueSlug("guard"),
      repo_url: "https://github.com/acme/guard",
    });
    await page.goto(`/apps/${app.id}`);
    await openTab(page, "Settings");
    const source = settingsSection(page, "Source");
    await source.getByLabel("Main file").fill("other.py");
    await expect(unsavedBar(page)).toContainText("Source › Main file — saving rebuilds the app");

    // another tab of the page: stay, the change kept
    await page.getByRole("tab", { name: "Builds", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Discard unsaved changes?" });
    await expect(dialog).toContainText("Your changes to Main file aren't saved.");
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(dialog).toBeHidden();
    await expect(page.getByRole("tab", { name: "Settings" })).toHaveAttribute("aria-selected", "true");
    await expect(source.getByLabel("Main file")).toHaveValue("other.py");

    // the browser asks before a reload; dismissed, the page stays as it is
    let asked = false;
    page.once("dialog", async (d) => {
      asked = d.type() === "beforeunload";
      await d.dismiss();
    });
    await page.reload({ timeout: 2_000 }).catch(() => undefined);
    expect(asked).toBe(true);
    await expect(source.getByLabel("Main file")).toHaveValue("other.py");

    // an in-app link: discard and go
    await page.getByRole("link", { name: "manage credentials" }).click();
    await dialog.getByRole("button", { name: "Discard changes" }).click();
    await expect(page).toHaveURL(/\/credentials$/);

    // nothing was saved
    await page.goto(`/apps/${app.id}`);
    await openTab(page, "Settings");
    await expect(settingsSection(page, "Source").getByLabel("Main file")).toHaveValue("streamlit_app.py");
    await expect(unsavedBar(page)).toBeHidden();
    // without changes, tabs switch at once
    await openTab(page, "Builds");
  });

  test("automatic deploys: polling, and the last webhook delivery", async ({ page, request }) => {
    const app = await createAppViaApi(request, {
      slug: uniqueSlug("hook"),
      repo_url: "https://github.com/acme/hook",
    });
    await page.goto(`/apps/${app.id}`);
    await openTab(page, "Settings");
    const deploys = settingsSection(page, "Automatic deploys");
    await expect(deploys.getByRole("radio", { name: /Push webhook/ })).toBeChecked();
    await expect(deploys).toContainText("Last delivery: none yet");

    // a delivery to the webhook URL shows as the last one
    const url = await deploys.getByRole("textbox", { name: "Webhook URL" }).inputValue();
    const res = await request.post(new URL(url).pathname, {
      headers: { "X-GitHub-Event": "ping" },
      data: { zen: "hi" },
    });
    expect(res.status()).toBeLessThan(300);

    await deploys.getByRole("radio", { name: /Webhook \+ polling/ }).check();
    await deploys.getByLabel("Check interval (minutes)").fill("15");
    await expect(deploys).toContainText("also checks main every 15 min");
    const bar = unsavedBar(page);
    await expect(bar).toContainText("Automatic deploys › Deploy on, Poll interval — applies at once");
    await bar.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByText("settings saved", { exact: true })).toBeVisible();

    await page.reload();
    await openTab(page, "Settings");
    await expect(deploys.getByRole("radio", { name: /Webhook \+ polling/ })).toBeChecked();
    await expect(deploys.getByLabel("Check interval (minutes)")).toHaveValue("15");
    await expect(deploys.getByTestId("last-delivery")).toContainText("ignored: not a push event");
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
    await appAction(page, /^Clone/);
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
    await appAction(page, /^Clone/);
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
    await expect(page.getByRole("columnheader", { name: "Deployed" })).toBeInViewport({ ratio: 1 });
  });
});
