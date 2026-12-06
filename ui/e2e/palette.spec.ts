import { expect, test, type Page } from "@playwright/test";
import { createAppViaApi, uniqueSlug } from "./helpers";

// The ⌘K jump palette and the keyboard shortcuts (issue #402).

const palette = (page: Page) => page.getByRole("dialog", { name: "Jump to an app or page" });
const combobox = (page: Page) => page.getByRole("combobox", { name: "Jump to an app or page" });

test.describe("Jump palette", () => {
  test("finds an app by a fuzzy slug and opens it, then lists it as recent", async ({ page, request }) => {
    const slug = uniqueSlug("jump");
    const app = await createAppViaApi(request, {
      slug,
      repo_url: "https://github.com/acme/dashboard",
      main_file: "app.py",
      tags: ["palette-e2e"],
    });

    await page.goto("/credentials");
    await expect(page.getByRole("navigation", { name: "main" })).toBeVisible();
    await page.keyboard.press("Control+k");
    await expect(palette(page)).toBeVisible();
    await expect(combobox(page)).toBeFocused();

    // by tag: the only app with it
    await combobox(page).fill("palette-e2e");
    const options = page.getByRole("option");
    await expect(options.filter({ hasText: slug })).toHaveCount(1);
    await expect(page.getByRole("status").filter({ hasText: /result/ })).toBeAttached();

    // by its slug, scattered
    await combobox(page).fill(slug.split("-").slice(0, 2).join(" "));
    await expect(options.first()).toContainText(slug);
    await expect(options.first()).toHaveAttribute("aria-selected", "true");
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(new RegExp(`/apps/${app.id}$`));
    await expect(palette(page)).toBeHidden();
    await expect(page.getByRole("heading", { name: slug })).toBeVisible();

    // the next empty palette lists it first, as recent
    await page.keyboard.press("Control+k");
    const recent = page.getByRole("group", { name: "Recent" });
    await expect(recent.getByRole("option").first()).toContainText(slug);
    await page.keyboard.press("Escape");
    await expect(palette(page)).toBeHidden();
  });

  test("opens from the top bar and goes to a page with the arrows; Esc returns focus", async ({ page }) => {
    await page.goto("/");
    const trigger = page.getByRole("button", { name: "Jump to an app or page" });
    await trigger.click();
    await combobox(page).fill("cred");
    await expect(page.getByRole("option").first()).toContainText("Credentials");
    await page.keyboard.press("Escape");
    await expect(palette(page)).toBeHidden();
    await expect(trigger).toBeFocused();

    await trigger.press("Enter");
    await combobox(page).fill("tokens");
    await page.keyboard.press("ArrowDown");
    await page.keyboard.press("ArrowUp");
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/\/tokens$/);
  });

  test("on a phone the jump box is an icon button", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 800 });
    await page.goto("/");
    const trigger = page.getByRole("button", { name: "Jump to an app or page" });
    await expect(trigger).toBeVisible();
    await expect(trigger.getByText("Jump to an app or page…")).toBeHidden();
    expect((await trigger.boundingBox())!.width).toBeLessThanOrEqual(40);
    await trigger.click();
    await expect(combobox(page)).toBeFocused();
  });
});

test.describe("Keyboard shortcuts", () => {
  test("/ focuses the apps search, from the apps page and from elsewhere", async ({ page, request }) => {
    await createAppViaApi(request, {
      slug: uniqueSlug("slash"),
      repo_url: "https://github.com/acme/dashboard",
      main_file: "app.py",
    });
    const search = page.getByRole("textbox", { name: "Filter apps by name, repository or tag" });

    await page.goto("/");
    await expect(search).toBeVisible();
    await page.locator("body").click({ position: { x: 5, y: 300 } });
    await page.keyboard.press("/");
    await expect(search).toBeFocused();
    await expect(search).toHaveValue(""); // the "/" isn't typed into it

    // while typing, "/" is just a character
    await search.pressSequentially("a/b");
    await expect(search).toHaveValue("a/b");
    await expect(search).toBeFocused();
    await search.fill("");

    // from another page: back to the apps, search focused
    await page.goto("/credentials");
    await expect(page.getByRole("navigation", { name: "main" })).toBeVisible();
    await page.keyboard.press("/");
    await expect(page).toHaveURL(/\/$/);
    await expect(search).toBeFocused();
  });

  test("g c, g a and ? work, but not while typing", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByRole("navigation", { name: "main" })).toBeVisible();

    await page.keyboard.press("g");
    await page.keyboard.press("c");
    await expect(page).toHaveURL(/\/credentials$/);
    await page.keyboard.press("g");
    await page.keyboard.press("a");
    await expect(page).toHaveURL(/\/$/);

    await page.keyboard.press("Shift+?");
    const help = page.getByRole("dialog", { name: "Keyboard shortcuts" });
    await expect(help).toBeVisible();
    await expect(help).toContainText("Go to credentials");
    await page.keyboard.press("Escape");
    await expect(help).toBeHidden();

    // typing "g c" in a field stays text
    await page.keyboard.press("Control+k");
    await combobox(page).pressSequentially("gc?");
    await expect(combobox(page)).toHaveValue("gc?");
    await expect(page).toHaveURL(/\/$/);
  });
});
