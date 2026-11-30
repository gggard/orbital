import { expect, test } from "@playwright/test";
import { uniqueSlug } from "./helpers";

test.use({ permissions: ["clipboard-read", "clipboard-write"] });

test("create, copy and revoke a token", async ({ page }) => {
  const name = uniqueSlug("token");
  await page.goto("/tokens");
  await expect(page.getByRole("heading", { name: "My tokens" })).toBeVisible();
  await page.getByRole("button", { name: "New token" }).click();

  const dialog = page.getByRole("dialog", { name: "New API token" });
  await dialog.getByLabel("Name").fill(name);
  await dialog.getByLabel("Expires in (days)").fill("7");
  await dialog.getByRole("button", { name: "Create" }).click();

  // shown once, with a copy button
  const created = page.getByRole("dialog", { name: "Token created" });
  const secret = created.getByText(/^orbpat_/);
  await expect(secret).toBeVisible();
  const token = (await secret.textContent())!;
  await created.getByRole("button", { name: "Copy" }).click();
  await expect(created.getByRole("button", { name: "Copied!" })).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(token);
  await created.getByRole("button", { name: "Close" }).click();
  await expect(created).toBeHidden();

  // listed as active, never shown again
  const row = page.getByRole("row").filter({ hasText: name });
  await expect(row.getByText("active")).toBeVisible();
  await expect(row.getByText("never")).toBeVisible();
  await expect(page.getByText(token)).toHaveCount(0);

  await row.getByRole("button", { name: "Revoke" }).click();
  const confirm = page.getByRole("dialog", { name: "Revoke token" });
  await expect(confirm).toContainText(name);
  await confirm.getByRole("button", { name: "Revoke" }).click();
  await expect(page.getByText(`Revoked "${name}"`)).toBeVisible();
  await expect(row.getByText("revoked")).toBeVisible();
  await expect(row.getByRole("button", { name: "Revoke" })).toHaveCount(0);

  // still revoked after a reload
  await page.reload();
  await expect(page.getByRole("row").filter({ hasText: name }).getByText("revoked")).toBeVisible();
});
