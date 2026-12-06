import { expect, test, type Page } from "@playwright/test";
import { openTab, settingsSection, uniqueSlug } from "./helpers";

// The New app dialog, repository first (issue #406), against the simulated
// git hosts of the local platform (e2e/simulated_git.py): the words of a
// repository's name decide what its inspection finds.

async function openDialog(page: Page) {
  await page.goto("/");
  await page.getByRole("button", { name: "New app", exact: true }).click();
  return page.getByRole("dialog", { name: "Deploy a new app" });
}

const check = (page: Page) => page.locator("#new-app-repo-check");

test.describe("New app dialog: the repository check", () => {
  test("fills the form in from a Streamlit repository and deploys it", async ({ page }) => {
    const dialog = await openDialog(page);
    // the URL field has the focus
    await page.keyboard.type("https://github.com/acme/forecast");
    await expect(check(page)).toHaveText(
      "Reachable · public · branch main · found app.py and requirements.txt",
    );
    await expect(dialog.getByRole("radio", { name: "Streamlit (detected)" })).toBeChecked();
    await expect(dialog.getByLabel(/^Name/)).toHaveValue("forecast");
    await expect(dialog.getByLabel("Main file")).toHaveValue("app.py");
    await expect(dialog.getByText("name filled in from the repository")).toBeVisible();
    await expect(dialog.getByRole("button", { name: /^Repository access/ })).toContainText(
      "not needed: public repository",
    );

    // the equivalent orbital.toml has only what isn't the default
    const slug = uniqueSlug("forecast");
    await dialog.getByLabel(/^Name/).fill(slug);
    await dialog.getByRole("button", { name: "orbital.toml" }).click();
    await expect(dialog.getByLabel("orbital.toml")).toHaveText(
      `slug = "${slug}"\nrepo_url = "https://github.com/acme/forecast"\nmain_file = "app.py"\n`,
    );

    await dialog.getByRole("button", { name: `Deploy ${slug}` }).click();
    await expect(dialog).toBeHidden();
    await expect(page.getByRole("heading", { name: slug })).toBeVisible();
    await openTab(page, "Settings");
    await expect(settingsSection(page, "Source").getByLabel("Main file")).toHaveValue("app.py");
  });

  test("detects a static site and a Python web app", async ({ page }) => {
    const dialog = await openDialog(page);
    const url = dialog.getByLabel("Git repository URL");
    await url.fill("https://github.com/acme/handbook");
    await url.blur();
    await expect(check(page)).toContainText("found index.html and package.json");
    await expect(dialog.getByRole("radio", { name: "Static site (detected)" })).toBeChecked();
    await expect(dialog.getByLabel("Output directory")).toBeVisible();
    // a static site has no secrets
    await expect(dialog.getByRole("button", { name: /^Secrets/ })).toBeHidden();

    await url.fill("https://github.com/acme/pricing-api");
    await url.blur();
    await expect(dialog.getByRole("radio", { name: "Python web app (detected)" })).toBeChecked();
    await expect(dialog.getByRole("textbox", { name: "Start command" })).toBeVisible();
    await expect(dialog.getByLabel(/^Name/)).toHaveValue("pricing-api");
  });

  test("a type the user chose stays chosen", async ({ page }) => {
    const dialog = await openDialog(page);
    await dialog.getByRole("radio", { name: /^Static site/ }).check();
    await dialog.getByLabel("Git repository URL").fill("https://github.com/acme/forecast");
    await dialog.getByLabel("Git repository URL").blur();
    await expect(check(page)).toContainText("Reachable");
    await expect(dialog.getByRole("radio", { name: "Static site" })).toBeChecked();
    await expect(dialog.getByRole("radio", { name: "Streamlit (detected)" })).not.toBeChecked();
  });

  test("a private repository opens Repository access, and a credential reaches it", async ({
    page,
    request,
  }) => {
    const name = uniqueSlug("cred");
    const res = await request.post("/api/v1/git-credentials", {
      data: { name, kind: "https_token", host: "github.com", token: "ghp_e2e_inspect_token" },
    });
    expect(res.status(), await res.text()).toBe(201);

    const dialog = await openDialog(page);
    await dialog.getByLabel("Git repository URL").fill("https://github.com/acme/private-models");
    await dialog.getByLabel("Git repository URL").blur();
    await expect(check(page)).toContainText("This repository is private");
    const access = dialog.getByRole("button", { name: /^Repository access/ });
    await expect(access).toHaveAttribute("aria-expanded", "true");
    await expect(access).toContainText("needed: the repository asks for a credential");
    await expect(dialog.getByText(/The repository asks for a credential: choose one/)).toBeVisible();
    // the check informs, it doesn't block
    await expect(dialog.getByRole("button", { name: /^Deploy private-models/ })).toBeEnabled();

    await dialog.getByRole("combobox", { name: "Repository access" }).click();
    await page.getByRole("option", { name: new RegExp(`^${name}`) }).click();
    await expect(check(page)).toContainText("Reachable · private · branch main");
    await expect(access).toContainText(name);
  });

  test("says what's wrong in plain words, without blocking the deploy", async ({ page }) => {
    const dialog = await openDialog(page);
    const url = dialog.getByLabel("Git repository URL");
    await url.fill("https://github.com/acme/missing");
    await url.blur();
    await expect(check(page)).toHaveText(
      "Repository not found. Check the URL; a private repository needs a credential.",
    );
    await expect(dialog.getByRole("button", { name: "Deploy missing" })).toBeEnabled();

    await url.fill("https://github.com/acme/unreachable");
    await url.blur();
    await expect(check(page)).toHaveText("The git host can't be reached. Check the host name in the URL.");

    await url.fill("https://github.com/acme/timeout");
    await url.blur();
    await expect(check(page)).toHaveText("The git host didn't answer in time.");

    // not a git URL: said once the field is left, and never inspected
    await url.fill("github.com/acme/forecast");
    await url.blur();
    await expect(dialog.getByText(/a remote git URL: https:\/\/host\/org\/repo/)).toBeVisible();
    await expect(check(page)).toBeEmpty();
    await expect(dialog.getByText("The repository URL isn't a remote git URL")).toBeVisible();
    await expect(dialog.getByRole("button", { name: /^Deploy/ })).toBeDisabled();
  });

  test("shows progress on a slow repository, and the form stays usable", async ({ page }) => {
    const dialog = await openDialog(page);
    await dialog.getByLabel("Git repository URL").fill("https://github.com/acme/slow-dashboard");
    await dialog.getByLabel("Git repository URL").blur();
    await expect(check(page)).toHaveText("Checking the repository…");
    await dialog.getByLabel(/^Name/).fill("still-typing");
    await expect(dialog.getByRole("button", { name: "Deploy still-typing" })).toBeEnabled();
    await expect(check(page)).toContainText("Reachable", { timeout: 10_000 });
    await expect(dialog.getByLabel("Main file")).toHaveValue("dashboard.py");
    await expect(dialog.getByLabel(/^Name/)).toHaveValue("still-typing");
  });

  test("Enter deploys a valid form", async ({ page }) => {
    const slug = uniqueSlug("enter");
    const dialog = await openDialog(page);
    await dialog.getByLabel("Git repository URL").fill("https://github.com/acme/forecast");
    await dialog.getByLabel(/^Name/).fill(slug);
    await dialog.getByLabel(/^Name/).press("Enter");
    await expect(dialog).toBeHidden();
    await expect(page.getByRole("heading", { name: slug })).toBeVisible();
  });
});
