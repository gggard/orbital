import { expect, test } from "@playwright/test";
import { uniqueSlug } from "./helpers";

// The git credentials page (issue #356) against the real control plane.
test("create and delete a git credential", async ({ page, request }) => {
  const name = uniqueSlug("cred");
  await page.goto("/");
  await page.getByRole("navigation", { name: "main" }).getByRole("link", { name: "Credentials" }).click();
  await expect(page).toHaveURL(/\/credentials$/);
  await expect(page.getByRole("heading", { name: "Git credentials" })).toBeVisible();

  await page.getByRole("button", { name: "New credential" }).click();
  const dialog = page.getByRole("dialog", { name: "New git credential" });
  await dialog.getByRole("textbox", { name: "Name", exact: true }).fill(name);
  await dialog.getByRole("textbox", { name: "Host", exact: true }).fill("github.com");
  await dialog.getByLabel("Token").fill("ghp_e2e_page_token_123");
  await dialog.getByRole("button", { name: "Create" }).click();
  await expect(dialog).toBeHidden();

  const row = page.getByRole("row").filter({ hasText: name });
  await expect(row).toContainText("HTTPS token");
  await expect(row).toContainText("One app (not attached yet)");
  await expect(row).toContainText("never");
  // write-only: neither the page nor the API has the secret
  await expect(page.locator("body")).not.toContainText("ghp_e2e_page_token_123");
  const listed = await (await request.get("/api/v1/git-credentials")).text();
  expect(listed).toContain(name);
  expect(listed).not.toContain("ghp_e2e_page_token_123");

  await row.getByRole("button", { name: `delete ${name}` }).click();
  await page
    .getByRole("dialog", { name: "Delete git credential" })
    .getByRole("button", { name: "Delete" })
    .click();
  await expect(page.getByText(`Deleted "${name}"`)).toBeVisible();
  await expect(page.getByRole("row").filter({ hasText: name })).toHaveCount(0);
});
